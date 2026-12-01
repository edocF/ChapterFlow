"""Linux 沙箱中的文件助手：逐级目录 FD + O_NOFOLLOW，拒绝符号链接与特殊文件。"""

# 由 SDK 作为固定 argv 执行；模型只提供 JSON 数据，不能替换助手源码。
FILE_SCRIPT = r"""
import json, os, stat, sys

MAX_BYTES = 262144

def parent(path, create=False):
    parts = path.split('/')
    if parts[:2] != ['', 'workspace'] or any(p in ('..', '') for p in parts[2:]):
        raise ValueError('Only /workspace task paths are allowed')
    fd = os.open('/workspace', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[2:-1]:
            if create:
                try: os.mkdir(part, 0o755, dir_fd=fd)
                except FileExistsError: pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd, parts[-1]
    except BaseException:
        os.close(fd)
        raise

def open_file(fd, name, flags):
    child = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644, dir_fd=fd)
    if not stat.S_ISREG(os.fstat(child).st_mode):
        os.close(child)
        raise ValueError('Only regular text files are supported')
    return child

def read_text(fd):
    with os.fdopen(os.dup(fd), 'rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('File exceeds the 256 KiB text-tool limit')
    return data.decode('utf-8')

def write_text(fd, content):
    data = content.encode('utf-8')
    if len(data) > MAX_BYTES:
        raise ValueError('File exceeds the 256 KiB text-tool limit')
    os.lseek(fd, 0, os.SEEK_SET)
    with os.fdopen(os.dup(fd), 'wb') as stream:
        stream.write(data)
        stream.flush()
    os.ftruncate(fd, len(data))

def main(args):
    operation, path = args['operation'], args['path']
    if path == '/workspace':
        if operation != 'list': raise ValueError('A file path is required')
        folder = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        name = None
    else:
        folder, name = parent(path, create=operation == 'write')
    try:
        if operation == 'list':
            directory = folder if name is None else os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            try:
                names = sorted(os.listdir(directory))
                entries = []
                for item in names[:500]:
                    mode = os.stat(item, dir_fd=directory, follow_symlinks=False).st_mode
                    kind = 'dir' if stat.S_ISDIR(mode) else 'link' if stat.S_ISLNK(mode) else 'file'
                    entries.append({'name': item, 'type': kind})
                return {'entries': entries, 'truncated': len(names) > 500}
            finally:
                if directory != folder: os.close(directory)
        flags = os.O_RDWR | os.O_CREAT if operation == 'write' else os.O_RDWR if operation == 'edit' else os.O_RDONLY
        file = open_file(folder, name, flags)
        try:
            if operation == 'read': return {'content': read_text(file)}
            if operation == 'write':
                write_text(file, args['content'])
                return {'written': len(args['content'])}
            if operation == 'edit':
                content = read_text(file)
                old, new = args['old_text'], args['new_text']
                if not old: raise ValueError('old_text must not be empty')
                if content.count(old) != 1: raise ValueError('old_text must match exactly once')
                line = content[:content.index(old)].count('\n') + 1
                content = content.replace(old, new, 1)
                write_text(file, content)
                start = max(1, line - 2)
                end = line + max(1, len(new.splitlines())) + 1
                return {'line': line, 'added': len(new.splitlines()), 'removed': len(old.splitlines()),
                        'snippet_start': start, 'snippet': content.splitlines()[start-1:end]}
            raise ValueError('Unknown filesystem operation')
        finally: os.close(file)
    finally: os.close(folder)

try:
    print(json.dumps(main(json.loads(sys.argv[1])), ensure_ascii=False))
except Exception as error:
    print(json.dumps({'error': str(error)}, ensure_ascii=False))
"""
