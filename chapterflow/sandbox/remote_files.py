"""Linux 沙箱中的文件助手：逐级目录 FD + O_NOFOLLOW，拒绝符号链接与特殊文件。"""

# 由 SDK 作为固定 argv 执行；模型只提供 JSON 数据，不能替换助手源码。
FILE_SCRIPT = r"""
import hashlib, json, os, stat, sys, uuid

MAX_BYTES = 262144

def parent(path, create=False):
    parts = path.split('/')
    fd = os.open('/' + parts[1], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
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

def revision(content):
    return hashlib.sha256(content.encode('utf-8')).hexdigest()

def write_text(folder, name, content):
    data = content.encode('utf-8')
    if len(data) > MAX_BYTES:
        raise ValueError('File exceeds the 256 KiB text-tool limit')
    temporary = '.save-' + uuid.uuid4().hex
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=folder)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, name, src_dir_fd=folder, dst_dir_fd=folder)
    finally:
        try: os.unlink(temporary, dir_fd=folder)
        except FileNotFoundError: pass

def main(args):
    operation, path = args['operation'], args['path']
    parts = path.split('/')
    if len(parts) < 2 or parts[0] != '' or parts[1] not in ('workspace', 'skills', 'memory') or any(p in ('..', '.', '') or '\\' in p or ':' in p for p in parts[2:]):
        raise ValueError('Use /workspace, /skills or /memory sandbox paths')
    if parts[1] != 'workspace' and operation not in ('read', 'list'):
        raise ValueError('Skill and memory mounts are read-only')
    if len(parts) == 2:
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
        try:
            file = open_file(folder, name, os.O_RDONLY)
        except FileNotFoundError:
            if operation != 'write': raise
            file = None
        try:
            content = read_text(file) if file is not None else ''
            if operation == 'read': return {'content': content, 'revision': revision(content)}
            if args.get('check_revision') and args.get('expected_revision') != (revision(content) if file is not None else None):
                raise ValueError('File changed; read it again before saving')
            if 'base_revision' in args and args['base_revision'] != (revision(content) if file is not None else None):
                raise ValueError('File changed after preview; read it again before saving')
            if operation == 'write':
                write_text(folder, name, args['content'])
                return {'written': len(args['content']), 'revision': revision(args['content'])}
            if operation in ('edit', 'preview_edit'):
                old, new = args['old_text'], args['new_text']
                if not old: raise ValueError('old_text must not be empty')
                if content.count(old) != 1: raise ValueError('old_text must match exactly once')
                line = content[:content.index(old)].count('\n') + 1
                base_revision = revision(content)
                content = content.replace(old, new, 1)
                start = max(1, line - 2)
                end = line + max(1, len(new.splitlines())) + 1
                result = {'line': line, 'added': len(new.splitlines()), 'removed': len(old.splitlines()),
                          'snippet_start': start, 'snippet': content.splitlines()[start-1:end]}
                if operation == 'preview_edit':
                    return dict(result, content=content, base_revision=base_revision)
                write_text(folder, name, content)
                return dict(result, revision=revision(content))
            raise ValueError('Unknown filesystem operation')
        finally:
            if file is not None: os.close(file)
    finally: os.close(folder)

try:
    print(json.dumps(main(json.loads(sys.argv[1])), ensure_ascii=False))
except Exception as error:
    print(json.dumps({'error': str(error)}, ensure_ascii=False))
"""
