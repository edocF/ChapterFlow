import { anchorId } from "../reading/anchors";
import type { DemoFault, PassageRef } from "../reading/types";

export type CompanionReply =
  | { status: "failed" }
  | { status: "interrupted"; text: string }
  | { status: "complete"; text: string; anchor: { elementId: string; label: string } | null };

const blockingAnchor = {
  elementId: anchorId("code", "阻塞的下载"),
  label: "阻塞的下载",
};

function referenceAnchor(reference: PassageRef | null) {
  if (!reference?.elementId) return null;
  return { elementId: reference.elementId, label: reference.label };
}

export function demoCompanionReply(input: {
  chapterId: string;
  text: string;
  reference: PassageRef | null;
  fault: DemoFault;
}): CompanionReply {
  if (input.fault === "reply_fail") return { status: "failed" };
  if (input.fault === "reply_interrupt") {
    return {
      status: "interrupted",
      text: "事件循环一次只推进一件已经就绪的工作。回复在说明阻塞之前中断了。",
    };
  }

  if (input.text.includes("定位失败")) {
    return {
      status: "complete",
      text: "这个问题可以单独解释，但你指向的原文不在当前这一章里。",
      anchor: { elementId: "block-missing-source", label: "已移除的段落" },
    };
  }

  const aboutCode = input.text.includes("阻塞") || input.text.includes("这段代码") || input.text.includes("帮我理解这段代码");
  if (input.chapterId.startsWith("async") && aboutCode) {
    return {
      status: "complete",
      text: "这里会阻塞，是因为 `requests.get` 要等网络响应回来才返回。等待的这段时间，当前线程不能去处理下一件工作，事件循环也只能停在这一次调用上。",
      anchor: blockingAnchor,
    };
  }

  if (input.text.includes("换个例子")) {
    if (input.chapterId.startsWith("async")) {
      return {
        status: "complete",
        text: "换一个例子：`time.sleep(3)` 会让当前线程干等三秒。这三秒里，同一个线程上的其他工作都排不上，和 `requests.get` 等网络是同一类阻塞。",
        anchor: referenceAnchor(input.reference) ?? blockingAnchor,
      };
    }
    return {
      status: "complete",
      text: "换一个例子：奶茶突然变得很受欢迎，价格没变，想买的人却多了。这是偏好变了，整条需求曲线向右移动，不是沿着原来的曲线换一个点。",
      anchor: referenceAnchor(input.reference),
    };
  }

  if (input.chapterId.startsWith("async")) {
    const quoted = input.reference?.excerpt ? `你标出的「${input.reference.excerpt.slice(0, 42)}」` : "这段代码";
    return {
      status: "complete",
      text: `${quoted}要看调用会不会马上把控制权交回来。会一直等到外部结果的调用，就会堵住当前线程。`,
      anchor: referenceAnchor(input.reference) ?? blockingAnchor,
    };
  }

  const quoted = input.reference?.excerpt ? `围绕你标出的「${input.reference.excerpt.slice(0, 42)}」：` : "";
  return {
    status: "complete",
    text: `${quoted}先看变化的是不是商品自己的价格。是的话，人沿着原来的需求曲线换一个点；不是的话，价格之外的条件改写了整张选择地图，曲线本身要移动。`,
    anchor: referenceAnchor(input.reference),
  };
}

export function demoAcceptFeedback(fault: DemoFault) {
  return fault !== "feedback_fail";
}
