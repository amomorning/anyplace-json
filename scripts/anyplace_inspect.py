"""交互式读图工具:把 ANY Place 导出的 .archijson 变成摘要、场地 graph 和地理定位。

不需要记参数,直接跑:

    uv run python scripts/anyplace_inspect.py

会先列出可读的文件,再问你要做什么(摘要 / 场地 graph / 地理配对 / 讲解)。
每个动作都会打印它调用的 shapely 图元与对应算法,菜单最后一项一次列全——
这是"代码对照表"。要的是通用几何时,直接用库:

    from anyplace_io import load_site
    from anyplace_graph import build_site_graph

脚本里用的话,给一个路径即可,只打印摘要:

    uv run python scripts/anyplace_inspect.py data/any-place-output.archijson
"""

from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import anyplace_report as report  # noqa: E402
from anyplace_io import georeference, load_site  # noqa: E402

ACTIONS = {
    "1": ("摘要:计数 / 高度规则 / 占地 / 道路长度 / 提示", "digest"),
    "2": ("场地 graph:半边结构(节点/边/面=街区),建筑地块挂接统计", "graph"),
    "3": ("地理配对:用同名 .geojson 恢复中心点经纬度(只打印)", "geo"),
    "4": ("讲解:上面每步用了什么图元和算法", "explain"),
}

# 每类输出涉及的步骤,键对应 report.PIPELINE 的第一列
STEPS = {
    "digest": ("count/length", "height rule"),
    "graph": ("footprint", "graph snap", "graph faces", "graph attach"),
    "geo": ("footprint", "georeference"),
    "explain": tuple(label for label, _ in report.PIPELINE),
}


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _pad(text: str, columns: int) -> str:
    return text + " " * max(0, columns - _width(text))


def ask(prompt: str):
    try:
        return input(prompt).strip()
    except EOFError:
        return None


def choose_file(patterns=("*.archijson", "*.json")) -> Path | None:
    """列出 ./data 与当前目录下的 archijson 让用户选;没有时允许粘贴路径。"""
    here = Path(".")
    seen: dict[int, Path] = {}
    for base in (here / "data", here):
        if not base.is_dir():
            continue
        for pat in patterns:
            for path in sorted(base.glob(pat)):
                if path.is_file() and path not in seen.values():
                    seen[len(seen) + 1] = path
    if seen:
        print("\n读哪个文件?")
        for i, path in seen.items():
            print(f"  {i}) {path.name}   <{path.parent}>")
        print("  0) 退出")
    else:
        print("\n没有 ./data/*.archijson。输入文件路径(回车退出):")
    raw = ask("> ")
    if raw in (None, "0", ""):
        return None
    try:
        return seen[int(raw)]
    except (KeyError, ValueError):
        path = Path(raw)
        return path if path.exists() else None


def choose_action() -> str | None:
    print("\n要做什么?")
    for key, (label, _) in ACTIONS.items():
        print(f"  {key}) {label}")
    print("  0) 换文件 / 退出")
    raw = ask("> ")
    if raw in (None, "0"):
        return None
    if raw not in ACTIONS:
        print("  没有这一项,再试一次。")
        return ""
    return ACTIONS[raw][1]


def print_pipeline(keys, indent="  "):
    want = {k for k in keys}
    for label, why in report.PIPELINE:
        if label in want:
            print(f"{indent}{_pad(label, 14)}{why}")


def do_digest(site):
    print(report.format_summary(site))


def do_graph(site):
    from anyplace_graph import build_site_graph, format_summary
    g = build_site_graph(site)
    print(format_summary(g))


def do_geo(site):
    gj_path = ask("  同一次导出的 .geojson 路径(data/ 下自动找,回车选第一个): ")
    candidates = []
    for base in (Path(".") / "data", Path(".")):
        if base.is_dir():
            candidates += sorted(base.glob("*.geojson"))
    if gj_path:
        gj = Path(gj_path)
    elif candidates:
        gj = candidates[0]
        print(f"  用 {gj}")
    else:
        print("  没找到 .geojson;地理配对需要同一次导出的 any-place-output.geojson")
        return
    result = georeference(site, gj)
    if result["center"] is None:
        print("  配对失败:两份文件建筑对不上(不是同一次导出?)")
        return
    lat, lon = result["center"]
    print(f"  中心点 lat {lat:.6f}, lon {lon:.6f}"
          f"(来源 {result.get('source', 'paired')})")
    if result.get("matched"):
        print(f"  匹配 {result['matched']}/{result['n_osm']} 栋,"
              f"残差 RMS {result['rms_m']:.2f} m"
              f"(≤1 m 即可信:顶点本身带 ±0.5 m 整米量化)")


def do_explain(site):
    print("  一条流水线,从 JSON 到几何/图结构:")
    print_pipeline([label for label, _ in report.PIPELINE])


def main(argv: list[str] | None = None, *, outdir: Path | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args:
        path = Path(args[0])
        site = load_site(path)
        print(report.format_summary(site))
        return 0

    while True:
        path = choose_file()
        if path is None:
            print("没找到 .archijson。把 any-place-output.archijson 放进 ./data/ 再跑,"
                  "或直接粘贴路径。")
            return 1
        try:
            site = load_site(path)
        except Exception as exc:
            print(f"  读不了:{exc}")
            continue
        print(f"\n已读取 {path.name}:建筑 {len(site.buildings)} 道路 {len(site.roads)} "
              f"地块 {len(site.blocks)}")
        processed = False
        while True:
            act = choose_action()
            if act is None:
                break
            if act == "":
                continue
            processed = True
            try:
                if act == "digest":
                    do_digest(site)
                elif act == "graph":
                    do_graph(site)
                elif act == "geo":
                    do_geo(site)
                elif act == "explain":
                    do_explain(site)
            except Exception as exc:
                print(f"  跳过:{exc}")
            if act in STEPS:
                print("  用到的图元与算法:")
                print_pipeline(STEPS[act])
        if processed:
            return 0  # 完整走完一次会话,正常退出(不因换文件退出而报错)
        # 内层退出后回到选文件
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
