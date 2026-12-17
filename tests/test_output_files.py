"""Latest Output files on disk: swapped in whole, and never outside OUTPUT_DIR."""

import hashlib

import pytest

from export_service.adapters.files.output_files import LocalOutputFiles


def test_finishing_a_partial_file_renames_it_and_measures_it(tmp_path):
    files = LocalOutputFiles(tmp_path)
    files.folder_for(7).mkdir()
    (tmp_path / "7" / "job-3.xlsx.partial").write_bytes(b"workbook bytes")

    size, sha256 = files.finish("7/job-3.xlsx.partial", "7/job-3.xlsx")

    assert (size, sha256) == (14, hashlib.sha256(b"workbook bytes").hexdigest())
    assert [path.name for path in (tmp_path / "7").iterdir()] == ["job-3.xlsx"]
    assert files.path("7/job-3.xlsx").read_bytes() == b"workbook bytes"


def test_deleting_a_file_that_is_already_gone_is_fine(tmp_path):
    LocalOutputFiles(tmp_path).delete("7/job-3.xlsx")


@pytest.mark.parametrize("relative", ["../outside.xlsx", "7/../../outside.xlsx"])
def test_a_path_outside_output_dir_is_refused(tmp_path, relative):
    files = LocalOutputFiles(tmp_path / "outputs")

    with pytest.raises(ValueError, match="outside OUTPUT_DIR"):
        files.path(relative)
    with pytest.raises(ValueError):
        files.delete(relative)
