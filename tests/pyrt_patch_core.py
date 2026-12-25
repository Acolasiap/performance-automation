# -*- coding: utf-8 -*-
"""无副作用的 PyInstaller exe / PYZ 字节码补丁纯函数核心。

供离线补丁脚本 import，避免每个脚本重复定义 parse_exe / find_code /
replace_code / compile_func / extract_func，也便于 unittest 直接覆盖。
本模块不读任何真实路径、不写文件、不修改 sys.path。
"""
import marshal
import struct
import textwrap
import types
import zlib

MAGIC = b"MEI\014\013\012\013\016"
PYZ_MAGIC4 = bytes.fromhex("cb0d0d0a")
PYZ_HEADER_LEN = 16
COOKIE_LEN = 88


def extract_func(src, name):
    """从反编译源码中按缩进提取函数定义文本。"""
    lines = src.splitlines(keepends=True)
    start = None
    for i, l in enumerate(lines):
        if l.strip().startswith('def ' + name + '('):
            start = i
            break
    if start is None:
        raise LookupError('找不到函数 ' + name)
    indent = len(lines[start]) - len(lines[start].lstrip())
    out = [lines[start]]
    for j in range(start + 1, len(lines)):
        l = lines[j]
        if not l.strip():
            out.append(l)
            continue
        cur = len(l) - len(l.lstrip())
        if cur <= indent and (l.strip().startswith('def ') or l.strip().startswith('class ') or l.strip().startswith('@')):
            break
        out.append(l)
    return ''.join(out)


def find_code(co, name):
    """广度/深度混合查找嵌套 code object；未命中返回 None（fail-closed）。"""
    stack = [co]
    while stack:
        cur = stack.pop()
        for k in cur.co_consts:
            if isinstance(k, types.CodeType):
                if k.co_name == name:
                    return k
                stack.append(k)
    return None


def replace_code(co, old_name, new_code):
    """递归替换指定名字的 code object，保留其余 consts 原序。"""
    new_consts = []
    for k in co.co_consts:
        if isinstance(k, types.CodeType):
            if k.co_name == old_name:
                new_consts.append(new_code)
            else:
                new_consts.append(replace_code(k, old_name, new_code))
        else:
            new_consts.append(k)
    return co.replace(co_consts=tuple(new_consts))


def compile_func(src, name, extra_ns=None, names=None):
    """以宽松占位命名空间编译函数源码，返回 code object。

    names: 自定义占位符号列表（不同补丁脚本的 globals 不同，需保持一致）。
    extra_ns: 额外显式注入的命名空间值。
    """
    class _Any:
        def __getattr__(self, k):
            return 0

        def __call__(self, *a, **kw):
            return self

    ns = {}
    for k in (names if names is not None else
              ['claim_verify', 'jev', 'claim_store', 'constants', 'CustomerRef', 'Any', 'Optional', 'dict']):
        ns[k] = _Any()
    if extra_ns:
        ns.update(extra_ns)
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(src)
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    return ns[name].__code__


def parse_exe(data, magic=MAGIC):
    """解析 PyInstaller PKG cookie 与 TOC；magic 缺失时抛 ValueError。"""
    cp = data.rfind(magic)
    if cp < 0:
        raise ValueError('PyInstaller cookie magic 未找到')
    if len(data) - cp < COOKIE_LEN:
        raise ValueError('PyInstaller cookie 长度不足')
    pkg_magic, pkg_len, toc_off, toc_len, pyver, pylib = struct.unpack('!8sIIii64s', data[cp:cp + COOKIE_LEN])
    pkg_start = cp + COOKIE_LEN - pkg_len
    if pkg_start < 0:
        raise ValueError('PKG 长度越界')
    pos, end = pkg_start + toc_off, pkg_start + toc_off + toc_len
    if pos < 0 or end > len(data) or end < pos:
        raise ValueError('TOC 越界')
    entries = []
    nlen = struct.calcsize('!iIIIBc')
    while pos < end:
        if pos + 4 > end:
            raise ValueError('TOC entry 长度不足')
        elen = struct.unpack('!i', data[pos:pos + 4])[0]
        if elen < nlen or pos + elen > end:
            raise ValueError('TOC entry 越界')
        epos, clen, ulen, cflag, typ = struct.unpack('!IIIBc', data[pos + 4:pos + 4 + nlen - 4])
        name = data[pos + 4 + nlen - 4:pos + elen].split(b'\0')[0].decode('utf-8', 'replace')
        entries.append({'name': name, 'off': epos, 'clen': clen, 'ulen': ulen, 'cflag': cflag, 'type': typ})
        pos += elen
    return cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries


def read_pyz(data, entry, pkg_start, magic=MAGIC):
    """从已解析的 exe 数据读取 PYZ.pyz 原始字节。"""
    pyz_off = pkg_start + entry['off']
    end = pyz_off + entry['clen']
    if pyz_off < 0 or end > len(data):
        raise ValueError('PYZ.pyz 越界')
    pyz = bytes(data[pyz_off:end])
    if pyz[:4] != b'PYZ\0':
        raise ValueError('PYZ.pyz 头缺失')
    return pyz


def parse_pyz_toc(pyz):
    """返回 (magic4, toc_list, toc_dict)。"""
    if len(pyz) < 12 or pyz[:4] != b'PYZ\0':
        raise ValueError('PYZ 头无效')
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    if tp < 0 or tp > len(pyz):
        raise ValueError('PYZ TOC 偏移越界')
    toc = list(marshal.loads(pyz[tp:]))
    return magic4, toc, dict(toc)


def load_module_code(pyz, toc_dict, module_name, magic4=PYZ_MAGIC4):
    """解压 PYZ 内指定模块的 code object，自动剥离 3.12 magic4 头。"""
    if module_name not in toc_dict:
        raise LookupError('PYZ 中缺少模块 ' + module_name)
    typ, mp, ml = toc_dict[module_name]
    raw = zlib.decompress(pyz[mp:mp + ml])
    header = raw[:PYZ_HEADER_LEN] if raw[:4] == magic4 else b''
    return marshal.loads(raw[len(header):])


def dump_module_code(co, magic4=PYZ_MAGIC4, header=None):
    """序列化并压缩 code object；header=None 时按 3.12 规则补 16 字节头。"""
    if header is None:
        header = magic4 + b'\0' * (PYZ_HEADER_LEN - len(magic4))
    return zlib.compress(header + marshal.dumps(co), 9)


def rebuild_pyz(pyz, magic4, toc, replacements):
    """按 replacements {module_name: new_blob} 重建 PYZ 字节（保序）。"""
    body = bytearray(b'\0' * 5)
    pos = 17
    new_toc = []
    for name, (t, p, l) in toc:
        comp = replacements.get(name, pyz[p:p + l])
        new_toc.append((name, (t, pos, len(comp))))
        body.extend(comp)
        pos += len(comp)
    return b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(new_toc)


def rebuild_exe_tail(data, pkg_start, entries, new_pyz, pyver, pylib, magic=MAGIC):
    """重建 PKG 数据与尾部 cookie，返回完整 exe 字节。"""
    out = bytearray()
    nes = []
    for e in entries:
        if e['name'] == 'PYZ.pyz':
            comp, cf = new_pyz, 0
        else:
            off = pkg_start + e['off']
            comp = bytes(data[off:off + e['clen']])
            cf = e['cflag']
        pos = len(out)
        out.extend(comp)
        ne = dict(e)
        ne['off'] = pos
        ne['clen'] = len(comp)
        ne['cflag'] = cf
        nes.append(ne)

    def align(n):
        return (n + 15) & ~15

    tb = bytearray()
    for e in nes:
        nm = e['name'].encode() + b'\0'
        es = align(struct.calcsize('!iIIIBc') + len(nm))
        en = struct.pack('!iIIIBc', es, e['off'], e['clen'], e['ulen'], e['cflag'], e['type']) + nm
        en += b'\0' * (es - len(en))
        tb.extend(en)
    to = len(out)
    out.extend(tb)
    cookie = magic + struct.pack('!IIii64s', len(out) + COOKIE_LEN, to, len(tb), pyver, pylib)
    out.extend(cookie)
    return bytes(data[:pkg_start]) + bytes(out)


def extract_named_consts(code_obj):
    """提取模块/类代码对象顶层赋值常量 {变量名: 常量值}（仅限 LOAD_CONST 紧跟 STORE_NAME 的简单赋值）。"""
    import dis
    ins = list(dis.get_instructions(code_obj))
    out = {}
    for i, x in enumerate(ins):
        if x.opname in ('STORE_NAME', 'STORE_GLOBAL') and i > 0 and ins[i - 1].opname == 'LOAD_CONST':
            try:
                hash(ins[i - 1].argval)
                out[str(x.argval)] = ins[i - 1].argval
            except TypeError:
                out[str(x.argval)] = repr(ins[i - 1].argval)
    return out


def assert_only_named_consts_changed(before_code, after_code, allowed_names):
    """门禁：断言补丁只允许改动 allowed_names 里的模块级常量，防止改 co_consts 共享值误伤同名常量槽（如 350 MAX_SEARCH_ROWS）。"""
    b = extract_named_consts(before_code)
    a = extract_named_consts(after_code)
    allow = set(allowed_names or [])
    diffs = []
    for k in sorted(set(b) | set(a)):
        if b.get(k, object()) != a.get(k, object()):
            diffs.append((k, b.get(k), a.get(k)))
    bad = [d for d in diffs if d[0] not in allow]
    if bad:
        raise AssertionError('检测到非白名单常量被改动: %s（允许改动白名单: %s）' % (bad, sorted(allow)))
    return diffs
