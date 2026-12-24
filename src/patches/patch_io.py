# -*- coding: utf-8 -*-
"""离线补丁脚本公共 I/O 与参数支持（无副作用）。

- env_path(name, default)：允许用 KFP_<NAME> 环境变量覆盖脚本内默认绝对路径，
  默认值保持不变，历史复现无需改源码。
- write_output(path, data)：统一写出点；支持 --dry-run / --check / KFP_DRY_RUN=1，
  用于在不写生产 exe 的前提下验证补丁定位与重建流程。
"""
import os
import sys


def env_path(name, default):
    return os.environ.get('KFP_' + name, default)


def dry_run():
    return '--dry-run' in sys.argv or os.environ.get('KFP_DRY_RUN') == '1'


def check_only():
    return '--check' in sys.argv or os.environ.get('KFP_CHECK_ONLY') == '1'


def write_output(path, data):
    size = len(data)
    if dry_run() or check_only():
        print('[%s] 跳过写出 %s (%d bytes)' % ('check' if check_only() else 'dry-run', path, size))
        return False
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    print('写出', path, os.path.getsize(path))
    return True
