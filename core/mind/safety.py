FORBIDDEN_TOOLS={'shell.exec','files.delete','system.shutdown','system.reboot','network.raw','package.install','crypto.transfer'}
FORBIDDEN_PATHS=('/etc','/usr','/bin','/sbin','/boot','C:\\Windows','C:\\Program Files')
def is_forbidden(action:dict)->tuple[bool,str]:
    tool=str((action or {}).get('tool',''))
    if tool in FORBIDDEN_TOOLS:return True,f'{tool} is forbidden by safety rules'
    path=str((action or {}).get('params',{}).get('path',''))
    if any(path.lower().startswith(p.lower()) for p in FORBIDDEN_PATHS):return True,f'path {path} is off-limits'
    return False,''
