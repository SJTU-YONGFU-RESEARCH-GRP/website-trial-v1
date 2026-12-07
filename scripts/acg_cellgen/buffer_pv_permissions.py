"""Private PV output preflight; no native process or input modification."""
import os,stat
from pathlib import Path

def verify_run_directory(path):
    p=Path(path)
    if not p.is_absolute() or p.is_symlink() or not p.is_dir():raise ValueError('canonical real output directory required')
    s=p.stat()
    if s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o777 or any(p.iterdir()):raise ValueError('new owned empty output directory must be mode 0777')
    attrs=os.listxattr(p)
    if any(x in attrs for x in ('system.posix_acl_access','system.posix_acl_default','security.selinux')):raise ValueError('unreviewed ACL or security label affects writability')
    return {'path':str(p),'mode':'0777','ownerUid':s.st_uid,'ownerGid':s.st_gid,'empty':True,'extendedAttributes':attrs,'permissionScope':'POSIX write+search allowed for every UID including immutable image user; explicit rw bind mount required.'}
