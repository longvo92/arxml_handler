"""Guards ported from the CodeGen Studio vendored copy: Python 3.8 paths and None handling."""

import stat
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
from lxml import etree as ET

import file_transaction
from arxml_parser import NS, Object, PatcherError
from paths import is_within
from validator import check_access


def test_is_within_matches_containment_and_equality(tmp_path):
    folder = tmp_path / "master"
    assert is_within(folder, folder)
    assert is_within(folder / "nested" / "a.arxml", folder)
    assert not is_within(folder, folder / "nested")
    # Lexical, not string-prefix, containment.
    assert not is_within(tmp_path / "master2", folder)
    assert not is_within(Path("a") / "b", Path("c"))


def test_is_within_accepts_str_arguments(tmp_path):
    folder = tmp_path / "master"
    assert is_within(str(folder / "a.arxml"), str(folder))
    assert is_within(folder / "a.arxml", str(folder))
    assert is_within(str(folder), folder)
    assert not is_within(str(tmp_path / "master2"), str(folder))


@pytest.mark.skipif(sys.version_info < (3, 9), reason="Path.is_relative_to needs Python 3.9")
@pytest.mark.parametrize(
    "path,root",
    [
        (PurePosixPath("/a/b"), PurePosixPath("/a/b")),
        (PurePosixPath("/a/b/c/d.arxml"), PurePosixPath("/a/b")),
        (PurePosixPath("/a"), PurePosixPath("/a/b")),
        (PurePosixPath("/a/bc"), PurePosixPath("/a/b")),
        (PurePosixPath("/a/b/../c"), PurePosixPath("/a/b")),
        (PurePosixPath("/a/b/../b/c"), PurePosixPath("/a/b")),
        (PurePosixPath("a/b"), PurePosixPath("/a")),
        (PurePosixPath("/a/b"), PurePosixPath("a")),
        (PurePosixPath("a/b"), PurePosixPath("a")),
        (PurePosixPath("/A/b"), PurePosixPath("/a")),
        (PureWindowsPath("C:/Data/Master/x.arxml"), PureWindowsPath("c:/data/master")),
        (PureWindowsPath("C:/Data/Master2"), PureWindowsPath("c:/data/master")),
        (PureWindowsPath("D:/Data/Master"), PureWindowsPath("C:/Data/Master")),
        (PureWindowsPath("Data/Master"), PureWindowsPath("C:/Data")),
    ],
)
def test_is_within_matches_is_relative_to(path, root):
    assert is_within(path, root) == path.is_relative_to(root)


def test_write_state_without_atime_falls_back_to_mtime(tmp_path):
    target = tmp_path / "file.arxml"
    target.write_bytes(b"old")
    mtime = 1_650_000_000_123_456_700
    state = file_transaction.FileState(
        b"restored", stat.S_IMODE(target.stat().st_mode), None, mtime
    )
    file_transaction._write_state(target, state)
    metadata = target.stat()
    assert target.read_bytes() == b"restored"
    assert metadata.st_mtime_ns == mtime


def test_nested_master_source_folders_are_rejected(tmp_path):
    class Side:
        def __init__(self, folder):
            self.folder = folder

    class Plan:
        master = Side(tmp_path / "source" / "master")
        source = Side(tmp_path / "source")

    with pytest.raises(PatcherError, match="no nesting"):
        file_transaction.commit_changes(Plan(), None, set(), {})


def element(xml: str) -> ET._Element:
    return ET.fromstring(f'<ROOT xmlns="{NS}">{xml}</ROOT>')[0]


def objects(*pairs):
    return {path: Object(path, Path("m.arxml"), element(xml)) for path, xml in pairs}


RUNNABLE = "/Pkg/Swc/Behavior/Run"


# The two check_access tests pin the current messages; the None guards only narrow types.
def test_check_access_without_accessed_variable_is_unsupported():
    node = element("<VARIABLE-ACCESS><SHORT-NAME>A</SHORT-NAME></VARIABLE-ACCESS>")
    message = check_access(node, RUNNABLE, "R-PORT-PROTOTYPE", {})
    assert message == "Only a single ACCESSED-VARIABLE/AUTOSAR-VARIABLE-IREF is supported"


def test_check_access_port_without_interface_reference_is_unsupported():
    node = element(
        "<VARIABLE-ACCESS><SHORT-NAME>A</SHORT-NAME><ACCESSED-VARIABLE><AUTOSAR-VARIABLE-IREF>"
        '<PORT-PROTOTYPE-REF DEST="R-PORT-PROTOTYPE">/Pkg/Swc/RPort</PORT-PROTOTYPE-REF>'
        '<TARGET-DATA-PROTOTYPE-REF DEST="VARIABLE-DATA-PROTOTYPE">/Pkg/If/New'
        "</TARGET-DATA-PROTOTYPE-REF></AUTOSAR-VARIABLE-IREF></ACCESSED-VARIABLE>"
        "</VARIABLE-ACCESS>"
    )
    available = objects(
        (
            "/Pkg/Swc/Behavior",
            "<SWC-INTERNAL-BEHAVIOR><SHORT-NAME>Behavior</SHORT-NAME></SWC-INTERNAL-BEHAVIOR>",
        ),
        (
            "/Pkg/Swc",
            "<APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>Swc</SHORT-NAME>"
            "</APPLICATION-SW-COMPONENT-TYPE>",
        ),
        ("/Pkg/Swc/RPort", "<R-PORT-PROTOTYPE><SHORT-NAME>RPort</SHORT-NAME></R-PORT-PROTOTYPE>"),
        (
            "/Pkg/If/New",
            "<VARIABLE-DATA-PROTOTYPE><SHORT-NAME>New</SHORT-NAME></VARIABLE-DATA-PROTOTYPE>",
        ),
    )
    message = check_access(node, RUNNABLE, "R-PORT-PROTOTYPE", available)
    assert message == "Access requires a port referencing an existing SENDER-RECEIVER-INTERFACE"
