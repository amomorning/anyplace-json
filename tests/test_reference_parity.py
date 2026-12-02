# -*- coding: utf-8 -*-
"""真实导出(南京玄武区,2024-11-11)的回归对账:数字锁死,防协议漂移。

这些数字直接由本读入器对真实文件的解析得到;它们同时是协议变更的哨兵——
任何重算不一致都意味着读入器语义变了。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import anyplace_io as aio  # noqa: E402

ASSETS = Path(__file__).resolve().parents[1] / "assets"
REF = ASSETS / "reference-nanjing.archijson"
REF_GJ = ASSETS / "reference-nanjing.geojson"


@pytest.fixture(scope="module")
def site():
    return aio.load_site(REF)


def test_file_identity(site):
    assert site.properties["VERSION"] == "1.0"
    assert site.properties["NAME"].startswith("ANY Place")
    assert site.properties["DATE"] == "11/11/2024, 3:54:46 PM"


def test_counts(site):
    assert len(site.buildings) == 113
    assert len(site.roads) == 97
    assert len(site.blocks) == 50
    assert len(site.other_elements) == 0


def test_height_rule_distribution(site):
    rules = {"height": 0, "levels": 0, "random": 0}
    for b in site.buildings:
        rules[b.rule] += 1
    assert rules == {"height": 1, "levels": 8, "random": 104}


def test_tallest_building(site):
    b = max(site.buildings, key=lambda x: x.height_m)
    assert b.name == "和平大厦"
    assert b.height_m == 140.0
    assert b.tags["building:levels"] == "25"  # 标签 height 在,但 color 是 0xFFFFFF → 规则 height
    assert b.rule == "height"


def test_footprint_total(site):
    total = sum(b.footprint_area_m2 for b in site.buildings)
    assert total == pytest.approx(120104.6, abs=1.0)


def test_road_length_total(site):
    total = sum(r.length_m for r in site.roads)
    assert total == pytest.approx(16018.5, abs=1.0)


def test_road_class_top(site):
    by = aio.summarize(site)["road_length_by_class_m"]
    assert list(by)[:3] == ["service", "tertiary", "footway"]
    assert by["service"] == pytest.approx(5247.6, abs=1.0)


def test_block_area_total(site):
    total = sum(k.area_m2 for k in site.blocks)
    assert total == pytest.approx(573306.7, abs=5.0)


def test_all_rings_closed_with_duplicate(site):
    """OSM 闭合 way 导出的环首尾重复;读入器要能正确去掉重复点。"""
    for b in site.buildings:
        if b.polygon.is_empty:
            continue
        ring = list(b.polygon.exterior.coords)
        assert ring[0] == ring[-1]  # shapely 环闭合
        assert sum(1 for p in ring[1:-1] if p == ring[0]) == 0  # 除闭合并无重复首点


def test_block_z_base(site):
    """地块 Prism 恒为 height=1、position.z=-1(铺在地面 -1~0)。"""
    from collections import Counter
    d = aio.read_archijson(REF)
    blocks = [e for e in d["geometryElements"]
              if (e.get("properties") or {}).get("type") == "block"]
    assert Counter(e["height"] for e in blocks) == {1.0: 50}
    assert Counter(e["position"]["z"] for e in blocks) == {-1.0: 50}


def test_georeference_recovers_center(site):
    """与同一次导出的 .geojson 配对,中心点应稳定复现。"""
    g = aio.georeference(site, REF_GJ)
    assert g["matched"] == 113
    assert g["n_osm"] == 113
    assert g["rms_m"] < 1.0  # 整米量化的理论水平 ~0.25 m
    lat, lon = g["center"]
    assert lat == pytest.approx(32.057978, abs=5e-4)
    assert lon == pytest.approx(118.789040, abs=5e-4)


def test_georeferenced_shapes_align_with_osm(site):
    """用恢复的中心点反投影 OSM 同名建筑,质心差应 <1 m(同名唯一时)。"""
    g = aio.georeference(site, REF_GJ)
    lat, lon = g["center"]
    op = aio.load_overpass(REF_GJ)
    checked = 0
    for b in site.buildings:
        if not b.name:
            continue
        ways = [w for w in op["ways"]
                if (w.get("tags") or {}).get("name") == b.name
                and (w.get("tags") or {}).get("building")]
        if len(ways) != 1:  # 同名多栋跳过(如 中大院)
            continue
        w = ways[0]
        vs = [aio.convert_to_xy((lat, lon), pt["lat"], pt["lon"])
              for pt in w["geometry"]]
        poly = aio._ring_polygon(vs)
        if poly is None:
            continue
        assert b.polygon.centroid.distance(poly.centroid) < 1.0
        checked += 1
    assert checked >= 60


def test_random_height_flag(site):
    codes = site.issue_codes()
    assert codes.get("random_heights") == 1
    assert codes.get("no_georeference") == 1
