import os
import subprocess
import sys

import pytest

from improc_mcp.api import Refused
from improc_mcp.roots import OutsideRoots, Roots


def test_roots_must_be_existing_absolute_folders(tmp_path):
    with pytest.raises(ValueError):
        Roots([])
    with pytest.raises(ValueError):
        Roots(["relative"])
    with pytest.raises(ValueError):
        Roots([str(tmp_path / "absent")])


def test_inside_and_outside(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "root2").mkdir()
    roots = Roots([str(root)])
    assert roots.inside(str(root / "a" / "x" / ".." / "b.txt")) == os.path.abspath(root / "a" / "b.txt")
    for bad in (str(tmp_path / "root2" / "x"),            # a folder whose name starts like the root
                str(root / ".." / "root2" / "x"),
                "relative/path", "", None, str(tmp_path)):
        with pytest.raises(OutsideRoots):
            roots.inside(bad)


def test_link_out_of_the_root_is_outside(tmp_path):
    root, other = tmp_path / "root", tmp_path / "other"
    root.mkdir()
    other.mkdir()
    try:
        os.symlink(other, root / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("links cannot be made here")
    with pytest.raises(OutsideRoots):
        Roots([str(root)]).inside(str(root / "link" / "x"))


def _junction(link, target):
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True)
    assert made.returncode == 0, made.stdout + made.stderr


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows matter")
def test_junction_out_of_the_root_is_outside(tmp_path):
    root, other = tmp_path / "root", tmp_path / "other"
    root.mkdir()
    other.mkdir()
    _junction(root / "junction", other)
    roots = Roots([str(root)])
    for bad in (root / "junction", root / "junction" / "x", root / "a" / ".." / "junction" / "x"):
        with pytest.raises(OutsideRoots):
            roots.inside(str(bad))
    assert os.listdir(other) == []


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows matter")
def test_junction_inside_the_root_is_kept_as_given(tmp_path):
    root = tmp_path / "root"
    (root / "real").mkdir(parents=True)
    _junction(root / "junction", root / "real")
    given = str(root / "junction" / "a.txt")
    assert Roots([str(root)]).inside(given) == given       # not the target of the junction


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows matter")
def test_root_behind_a_junction_is_kept_as_given(tmp_path, monkeypatch):
    # stands for a mapped drive letter too: the root and the paths under it stay in the form that was given
    (tmp_path / "real").mkdir()
    _junction(tmp_path / "junction", tmp_path / "real")
    roots = Roots([str(tmp_path / "junction")])
    assert roots.folders == [str(tmp_path / "junction")]
    assert roots.inside(str(tmp_path / "junction" / "a")) == str(tmp_path / "junction" / "a")
    assert roots.inside(str(tmp_path / "real" / "a")) == str(tmp_path / "real" / "a")      # the same folder


@pytest.mark.skipif(sys.platform != "win32", reason="the prefix is a Windows matter")
def test_long_path_prefix_is_accepted_and_removed(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "other").mkdir()
    roots = Roots(["\\\\?\\" + str(root)])
    assert roots.folders == [str(root)]
    assert roots.inside("\\\\?\\" + str(root / "a.txt")) == str(root / "a.txt")
    assert roots.inside("//?/" + str(root / "a.txt")) == str(root / "a.txt")
    with pytest.raises(OutsideRoots):
        roots.inside("\\\\?\\" + str(tmp_path / "other" / "a.txt"))
    with pytest.raises(OutsideRoots):
        roots.inside("\\\\?\\" + str(root / ".." / "other" / "a.txt"))


@pytest.mark.skipif(sys.platform != "win32", reason="the prefix is a Windows matter")
def test_long_path_prefix_of_a_share():
    from improc_mcp.roots import plain
    assert plain("\\\\?\\UNC\\server\\share\\a") == "\\\\server\\share\\a"
    assert plain("\\\\?\\unc\\server\\share\\a") == "\\\\server\\share\\a"
    assert plain("\\\\server\\share\\a") == "\\\\server\\share\\a"
    assert plain("C:\\a") == "C:\\a"


def test_new_config_keeps_the_paths_as_given(site):
    site.source("a", ["s1"])
    import yaml
    made = site.api.new_config(os.path.join(site.root, "x", "..", "p2.yaml"), [site.data], site.out, "Etc/UTC")
    with open(os.path.join(site.root, "p2.yaml"), encoding="utf8") as fh:
        cfg = yaml.safe_load(fh)
    assert cfg["sources"] == [site.data] and cfg["output_root"] == site.out
    assert cfg["config_dir"] == site.root
    assert made["config_file"] == os.path.join(site.root, "p2.yaml")


def test_tools_refuse_paths_outside(site):
    site.source("a", ["s1"])
    with pytest.raises(OutsideRoots):
        site.api.new_config(os.path.join(site.outside, "p.yaml"), [site.data], site.out, "Etc/UTC")
    with pytest.raises(OutsideRoots):
        site.api.new_config(site.config, [site.outside], site.out, "Etc/UTC")
    with pytest.raises(OutsideRoots):
        site.api.new_config(site.config, [site.data], site.outside, "Etc/UTC")
    assert not os.path.exists(site.config)
    with pytest.raises(OutsideRoots):
        site.api.verify_output(site.outside)
    with pytest.raises(OutsideRoots):
        site.api.verify_series(os.path.join(site.outside, "a.fake"), 0, os.path.join(site.out, "a.ome.tif"),
                               site.out)
    assert site.api.list_jobs()["jobs_total"] == 0


@pytest.mark.parametrize("key", ["sources", "output_root", "work_dir", "config_dir"])
def test_configuration_reaching_outside_is_refused(site, key):
    site.source("a", ["s1"])
    values = {"sources": [site.data], "output_root": site.out, "work_dir": site.work, "config_dir": site.root,
              "timezone": "Etc/UTC"}
    values[key] = [site.outside] if key == "sources" else site.outside
    import yaml
    with open(site.config, "w", encoding="utf8") as fh:
        yaml.safe_dump(values, fh)
    for call in (site.api.catalog, site.api.convert, site.api.qa, site.api.read_records):
        with pytest.raises(OutsideRoots):
            call(site.config)
    assert site.api.list_jobs()["jobs_total"] == 0
    assert os.listdir(site.outside) == []


def test_placeholder_configuration_is_refused(site):
    with open(site.config, "w", encoding="utf8") as fh:
        fh.write(f"sources:\n  - '<data-root>'\noutput_root: {site.out!r}\nwork_dir: {site.work!r}\n"
                 f"config_dir: {site.root!r}\n")
    with pytest.raises(Refused, match="placeholder"):
        site.api.catalog(site.config)