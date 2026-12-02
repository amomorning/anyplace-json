# -*- coding: utf-8 -*-
"""报告层与交互式 CLI 测试:摘要表、PIPELINE 对照、场地 graph 动作、地理配对。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import anyplace_io as aio  # noqa: E402
import anyplace_report as report  # noqa: E402

SAMPLE = Path(__file__).resolve().parents[1] / "assets" / "sample-site.archijson"
REF = Path(__file__).resolve().parents[1] / "assets" / "reference-nanjing.archijson"
REF_GJ = Path(__file__).resolve().parents[1] / "assets" / "reference-nanjing.geojson"


@pytest.fixture(scope="module")
def site():
    return aio.load_site(SAMPLE)


def test_format_summary(site):
    text = report.format_summary(site)
    assert "建筑 7" in text
    assert "预估" in text
    assert "height_edited" in text
    assert "高度来源" in text   # 新版导出带 heightSource,摘要显式列出来源分布


def test_pipeline_documents_graph_steps():
    labels = [label for label, _ in report.PIPELINE]
    for want in ("footprint", "height rule", "georeference",
                 "graph snap", "graph faces", "graph attach"):
        assert want in labels


def test_inspect_cli_summary(capsys):
    import anyplace_inspect as cli
    rc = cli.main([str(SAMPLE)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "建筑 7" in out


def test_inspect_cli_interactive(tmp_path, monkeypatch, capsys):
    """非交互管道:选文件 → 摘要 → 退出。"""
    import anyplace_inspect as cli
    answers = iter([str(SAMPLE), "1", "0", "0"])

    def fake_ask(prompt):
        try:
            return next(answers)
        except StopIteration:
            return "0"

    monkeypatch.setattr(cli, "ask", fake_ask)
    rc = cli.main([], outdir=tmp_path)
    assert rc == 0
    assert "高度规则" in capsys.readouterr().out


def test_inspect_cli_graph_action(tmp_path, monkeypatch, capsys):
    """动作 2:场地 graph(半边结构摘要)。"""
    import anyplace_inspect as cli
    answers = iter([str(SAMPLE), "2", "0", "0"])
    monkeypatch.setattr(cli, "ask", lambda p: next(iter(answers), "0"))
    rc = cli.main([], outdir=tmp_path)
    assert rc == 0
    out = capsys.readouterr().out
    assert "场地 graph" in out and "街区" in out


def test_inspect_cli_geo_action(tmp_path, monkeypatch, capsys):
    """动作 3:地理配对只打印中心点,不写文件(本仓库面向通用几何)。"""
    import anyplace_inspect as cli
    answers = iter([str(REF), "3", str(REF_GJ), "0", "0"])
    monkeypatch.setattr(cli, "ask", lambda p: next(iter(answers), "0"))
    rc = cli.main([], outdir=tmp_path)
    assert rc == 0
    out = capsys.readouterr().out
    assert "中心点" in out and "32.05" in out
    assert not (tmp_path / "wgs84.geojson").exists()
