#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
make_config.py — 从权威基准派生运行时 config（"基准 + 运行时派生" 策略）

设计背景
========
config/ 目录只保留每个 PDK 的**权威基准** config.json（+ 规则文件 rules_*.json）。
本次运行的变体（改 track 数、开 placement_only、调 SA/DP 参数等）一律**不写回 config/**，
而是用本脚本从基准派生生成，落到 run 输出目录（如 output/<job>/run_config.json）。

派生规则（后写覆盖先写）：
    1. template_all_params.json   —— 全参数权威模板，提供缺失键的默认值（107 个参数）
    2. --base 指定的 PDK 基准     —— 覆盖 PDK 相关默认值（tech / 工艺特定参数）
    3. --set key=value            —— 本次运行显式覆盖

用法
====
    # 基础：GF180 6T placement-only，输出到 run 目录
    python3 scripts/make_config.py \\
        --pdk gf180 --track 6 --mode placement_only \\
        --output proj/autocellgen-cmos/output/benchmark/run_config.json

    # 完全控制：任意键覆盖（可多次 --set）
    python3 scripts/make_config.py \\
        --base proj/autocellgen-cmos/config/gf180/config.json \\
        --set track_num=9 \\
        --set placement_only=false \\
        --set routing_stage_enable=true \\
        --output /tmp/run_config.json

    # 指定布局算法（--algo 预设 placement_algorithm + 联动参数，可与 --mode 组合）
    #   支持: dp, sa_exp, sa_lin, sa_log, greedy_min, greedy_max, greedy_deg,
    #         greedy_rnd, hc_fi, hc_bi, ga, random
    python3 scripts/make_config.py \\
        --pdk gf180 --track 9 --mode placement_only --algo sa_log \\
        --output /tmp/run_sa_log.json

    # 只读模板默认值（调试用）
    python3 scripts/make_config.py --pdk gf180 --show-defaults

键类型推断：
    --set 的值优先沿用基准/template 中该键的 JSON 类型；若键不存在，
    按 JSON 字面量推断（true/false→bool，纯数字→int/float，其余→str）。
"""
import argparse
import json
import os
import sys

# 项目根（脚本位于 <root>/scripts/）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# template_all_params.json 与各 PDK 基准的定位
TEMPLATE = os.path.join(ROOT, "proj", "autocellgen-cmos", "config", "template_all_params.json")
CMOS_CONFIG_DIR = os.path.join(ROOT, "proj", "autocellgen-cmos", "config")
DR_CONFIG_DIR = os.path.join(ROOT, "proj", "autocellgen-DR", "config")

# 注释键（_comment_*）不是真参数，但保留在输出中作为文档
COMMENT_PREFIX = "_comment_"

# --algo 预设：算法名 → 一组覆盖键值（placement_algorithm + 联动参数）
# 注意：与 C++ main.cpp 的算法分发一致（dp/sa_*/greedy_*/hc_*/ga/random）。
ALGO_OVERRIDES = {
    "dp":         [("placement_algorithm", "dp")],
    "sa_exp":     [("placement_algorithm", "sa_exp"), ("sa_cooling", "exponential")],
    "sa_lin":     [("placement_algorithm", "sa_lin"), ("sa_cooling", "linear"), ("sa_linear_delta", "5.0")],
    "sa_log":     [("placement_algorithm", "sa_log"), ("sa_cooling", "logarithmic"), ("sa_log_c", "100.0")],
    "greedy_min": [("placement_algorithm", "greedy_min")],
    "greedy_max": [("placement_algorithm", "greedy_max")],
    "greedy_deg": [("placement_algorithm", "greedy_deg")],
    "greedy_rnd": [("placement_algorithm", "greedy_rnd")],
    "hc_fi":      [("placement_algorithm", "hc_fi")],
    "hc_bi":      [("placement_algorithm", "hc_bi")],
    "ga":         [("placement_algorithm", "ga")],
    "random":     [("placement_algorithm", "random")],
}


def _infer_type(value: str, fallback=None):
    """推断 --set 值类型：优先 fallback 的类型，否则按 JSON 字面量推断。"""
    if fallback is not None:
        if isinstance(fallback, bool):
            s = value.strip().lower()
            if s in ("true", "false"):
                return s == "true"
            # fallback 是 bool 但值不是 true/false，仍尝试字面量
        elif isinstance(fallback, int):
            try:
                return int(value)
            except ValueError:
                pass
        elif isinstance(fallback, float):
            try:
                return float(value)
            except ValueError:
                pass
    # 字面量推断
    s = value.strip()
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    # 尝试 JSON 数组/对象（用于嵌套参数，如 fm_optimization）
    if s.startswith("{") or s.startswith("["):
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            pass
    return s


def _locate_base(pdk):
    """根据 PDK 名定位 cmos/DR 分支的权威基准 config.json。"""
    for base_dir in (CMOS_CONFIG_DIR, DR_CONFIG_DIR):
        cand = os.path.join(base_dir, pdk, "config.json")
        if os.path.exists(cand):
            return cand
        cand = os.path.join(base_dir, "config.json")
        if os.path.exists(cand):
            # 仅当该分支的 config.json 的 tech 匹配时采用
            try:
                with open(cand) as f:
                    if json.load(f).get("tech") == pdk:
                        return cand
            except Exception:
                pass
    return None


def build_config(base_path, overrides, template_path=TEMPLATE):
    """合并 template → base → overrides，返回完整 dict。"""
    cfg = {}
    if os.path.exists(template_path):
        with open(template_path) as f:
            cfg = json.load(f)
    if base_path and os.path.exists(base_path):
        with open(base_path) as f:
            base = json.load(f)
        # base 覆盖 template；但保留 template 里的注释键顺序（在 base 没有的键前）
        for k, v in base.items():
            cfg[k] = v
    for key, val in overrides.items():
        cfg[key] = _infer_type(val, fallback=cfg.get(key))
    return cfg


def main():
    ap = argparse.ArgumentParser(
        description="从权威基准派生运行时 config（不污染 config/ 目录）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--pdk", default=None, help="PDK 名（gf180/asap7/sky130/freepdk15/freepdk45/cadence90 等），自动定位权威基准")
    ap.add_argument("--base", default=None, help="显式指定基准 config.json 路径（优先于 --pdk）")
    ap.add_argument("--template", default=TEMPLATE, help=f"全参数模板路径（默认 {TEMPLATE}）")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="覆盖参数，可多次指定，如 --set track_num=6 --set placement_only=true")
    ap.add_argument("--track", type=int, default=None, help="便捷参数：设置 track_num")
    ap.add_argument("--num-rows", type=int, default=None, help="便捷参数：设置 num_rows（多行布局行数，1=单行）")
    ap.add_argument("--mode", choices=["placement_only", "route", "sa_placement_only"],
                    default=None, help="便捷参数：模式预设")
    ap.add_argument("--algo", choices=list(ALGO_OVERRIDES.keys()),
                    default=None,
                    help="便捷参数：预设布局算法（placement_algorithm + 联动参数，如 sa_cooling）。"
                         "支持: " + ", ".join(ALGO_OVERRIDES.keys()) + "。可与 --mode 组合。")
    ap.add_argument("--output", default=None, help="输出派生 config 的路径（不落 config/，建议 output/ 或 /tmp 下）")
    ap.add_argument("--show-defaults", action="store_true", help="打印 template 默认值并退出")
    args = ap.parse_args()

    if args.show_defaults:
        with open(args.template) as f:
            json.dump(json.load(f), sys.stdout, indent=2)
        print()
        return 0

    # 基准路径
    base_path = args.base
    if base_path is None and args.pdk:
        base_path = _locate_base(args.pdk)
        if base_path is None:
            print(f"[make_config] 错误：找不到 PDK '{args.pdk}' 的权威基准 config.json", file=sys.stderr)
            return 1

    # 便捷参数 → 覆盖
    overrides = {}
    if args.track is not None:
        overrides["track_num"] = str(args.track)
    if args.num_rows is not None:
        overrides["num_rows"] = str(args.num_rows)
    if args.mode == "placement_only":
        overrides["placement_only"] = "true"
        overrides["routing_stage_enable"] = "false"
    elif args.mode == "route":
        overrides["placement_only"] = "false"
        overrides["routing_stage_enable"] = "true"
    elif args.mode == "sa_placement_only":
        overrides["placement_only"] = "true"
        overrides["routing_stage_enable"] = "false"
        overrides["placement_algorithm"] = "sa"
    if args.algo:
        for k, v in ALGO_OVERRIDES[args.algo]:
            overrides[k] = v
    for kv in args.set:
        if "=" not in kv:
            print(f"[make_config] 错误：--set 需为 KEY=VALUE 格式，得到 '{kv}'", file=sys.stderr)
            return 1
        k, v = kv.split("=", 1)
        overrides[k] = v

    cfg = build_config(base_path, overrides, args.template)

    # 无 --output：打印到 stdout
    if args.output is None:
        json.dump(cfg, sys.stdout, indent=2)
        print()
        return 0

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w") as f:
        json.dump(cfg, f, indent=2)
    # 附注源信息（作为注释键写入文件，C++ 会忽略 _comment_*）
    with open(args.output, "r") as f:
        text = f.read()
    src_info = "  \"_comment_derived\": \"generated by scripts/make_config.py"
    if base_path:
        src_info += f"; base={os.path.relpath(base_path, ROOT)}"
    if args.algo:
        src_info += f"; algo={args.algo}"
    src_info += "\","
    text = text.replace("{\n", "{\n" + src_info + "\n", 1)
    with open(args.output, "w") as f:
        f.write(text)
    print(f"[make_config] 已生成: {args.output}")
    print(f"[make_config] 基准: {base_path or '(template only)'}")
    print(f"[make_config] 覆盖: {overrides or '(无)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
