import os
from pathlib import Path
from unittest.mock import patch
import pytest
from buffer_pv_permissions import verify_run_directory

def test_default_output_mode_rejected(tmp_path):
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError):verify_run_directory(tmp_path)

def test_known_successful_output_mode_allows_every_uid(tmp_path):
    tmp_path.chmod(0o777)
    assert verify_run_directory(tmp_path)['mode']=='0777'

def test_nonempty_directory_rejected(tmp_path):
    tmp_path.chmod(0o777);(tmp_path/'prior').write_text('')
    with pytest.raises(ValueError):verify_run_directory(tmp_path)

def test_symlink_and_acl_rejected(tmp_path):
    p=tmp_path/'out';p.mkdir(mode=0o777);p.chmod(0o777);link=tmp_path/'link';link.symlink_to(p)
    with pytest.raises(ValueError):verify_run_directory(link)
    with patch('buffer_pv_permissions.os.listxattr',return_value=['system.posix_acl_access']):
        with pytest.raises(ValueError):verify_run_directory(p)
