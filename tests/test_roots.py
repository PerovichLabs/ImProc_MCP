import os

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
    assert roots.inside(str(root / "a" / "b.txt")) == os.path.realpath(root / "a" / "b.txt")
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