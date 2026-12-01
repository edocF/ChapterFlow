"""终端输入和事件显示独立运行，工作期间仍能接收 /stop。"""

import asyncio
import threading


async def read_line(prompt):
    loop = asyncio.get_running_loop()
    result = loop.create_future()

    def deliver(value, error):
        if result.done():
            return
        if error is not None:
            result.set_exception(error)
        else:
            result.set_result(value)

    def read():
        value, error = None, None
        try:
            value = input(prompt)
        except EOFError:
            pass
        except Exception as caught:
            error = caught
        try:
            loop.call_soon_threadsafe(deliver, value, error)
        except RuntimeError:
            pass  # 退出时控制台读取可能仍未返回，不再向已关闭的循环投递。

    # Windows 的阻塞 input 不能被 task.cancel 中断；不让它拖住 Runner 的线程池退出。
    threading.Thread(target=read, daemon=True, name="agent-console-input").start()
    return await result


async def present_turn(turn, emit):
    label = turn.id[:8]
    async for event in turn.events():
        if event.kind == "turn_started":
            emit(f"[开始] {label}")
        elif event.kind == "model_started":
            emit(f"[Agent] {label} 正在请求模型")
        elif event.kind == "sandbox_preparing":
            emit(f"[环境] {label} 正在准备会话沙箱")
        elif event.kind == "message":
            emit(event.text)
        elif event.kind == "tool_started":
            emit(f"[工具] {label} {event.tool_name} 开始")
        elif event.kind == "tool_finished":
            emit(f"[工具] {label} {event.tool_name} 已返回")
        elif event.kind == "turn_finished":
            if turn.dropped_progress:
                emit(f"[过程] {label} 历史缓冲已淘汰 {turn.dropped_progress} 条旧进度")
            reply = await turn.wait()
            if event.status == "completed":
                emit(f"\n{reply}")
                emit(f"[完成] {label}")
            elif event.status == "cancelled":
                emit(f"[已取消] {label}；会话与沙箱保留，工具副作用可能已发生。")
            else:
                emit(f"[失败] {label} {event.text}")
            return event.status


async def run_interactive(runtime, session_key, emit, *, read_input=read_line):
    emit("输入消息开始；/stop 取消当前任务；/resume 恢复失败回合；/exit 退出。")
    presenters = set()
    try:
        while True:
            line = await read_input("You: ")
            if line is None or line.strip().lower() in ("/exit", "exit", "quit"):
                break
            line = line.strip()
            if not line:
                continue
            active = runtime.active_turn
            busy = active is not None and not active.done
            if line == "/stop":
                if busy and active is not None:
                    emit("正在取消当前任务并清理执行状态……")
                    await runtime.cancel(active.id)
                else:
                    emit("当前没有运行任务。")
                continue
            if busy:
                emit("当前任务仍在运行；输入 /stop 取消，或等待它结束后再发新消息。")
                continue
            turn = runtime.start(
                None if line == "/resume" else line, session_key, resume=line == "/resume"
            )
            presenter = asyncio.create_task(present_turn(turn, emit))
            presenters.add(presenter)
            presenter.add_done_callback(presenters.discard)
    finally:
        await runtime.close()
        if presenters:
            await asyncio.gather(*presenters)
