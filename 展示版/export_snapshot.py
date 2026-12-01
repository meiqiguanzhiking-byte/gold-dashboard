"""复用既有只读处理逻辑，按页面白名单输出一个可公开审阅的精简快照。"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "后端"))

from comex import summarize_comex
from config import DATA_DIR
from data_loader import load_tables, now_iso
from indicators import build_indicators
from deliveries import build_deliveries, SOURCE as DELIVERY_SOURCE
from public_report import build_public_report
from daily_news import public_news
from spot_research import read_spot_market, SOURCE as SPOT_RESEARCH_SOURCE

METADATA_FIELDS = (
    "cny_carried_records",
    "indicator_id", "indicator_name", "unit", "frequency", "source", "sheet", "updated_at",
    "coverage_start", "coverage_end", "record_count", "valid_count", "missing_count", "status", "statuses",
    "delay_days", "automation_status", "fund", "region", "country",
    "change_unit", "change_kind", "price_basis", "source_unit", "source_reference", "method",
    "window_observations", "annualization_days", "public_use_status",
    "input_sources", "input_indicators", "cutoff_date", "cutoff_timezone", "comparison_basis", "grams_per_troy_ounce", "latest_valid_date",
    "display_digits", "observation_time", "observation_timezone", "index_symbol", "series_id",
    "aggregation_included", "aggregation_scope", "scope_entity_count", "coverage_basis", "reporting_evidence",
    "calculation",
    "bank_fx_currency", "bank_fx_group", "bank_fx_path", "bank_fx_leg",
    "futures_product", "main_futures_product", "contract_expiry", "source_contract", "exchange", "contract_expiries",
)


def pick(value, fields):
    return {key: value[key] for key in fields if key in value}


def validate_public(value):
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    if re.search(r"\b[A-Za-z]:[\\/]|\\\\|localhost|127\.0\.0\.1|Traceback|BEGIN (?:RSA |OPENSSH )?PRIVATE KEY", text, re.I):
        raise ValueError("快照包含不适合发布的信息；未写入数据")


def export(*, preserve_spot_research=False):
    policy = json.loads((ROOT / "展示版" / "公开范围.json").read_text(encoding="utf-8"))
    tables, files, _ = load_tables(DATA_DIR)
    groups = build_indicators(tables)
    allowed = set(policy["indicator_ids"])
    if policy.get("include_bank_fx"):
        allowed.update(item["metadata"]["indicator_id"] for item in groups["price"]
                       if item["metadata"].get("bank_fx_currency"))
    if policy.get("include_international_futures"):
        allowed.update(item["metadata"]["indicator_id"] for item in groups["price"]
                       if item["metadata"].get("futures_product") or item["metadata"].get("main_futures_product"))
    allowed.update(f"domestic_{code}_{field}" for code in policy["fund_codes"] for field in policy["fund_fields"])
    if policy["include_existing_country_rankings"]:
        allowed.update(item["metadata"]["indicator_id"] for item in groups["central-bank"]
                       if item["metadata"].get("country") and item["metadata"]["country"] not in policy["excluded_country_columns"])
    blocked = set(policy["withheld_indicators"])
    for items in groups.values():
        for item in items:
            metadata = item["metadata"]
            dependencies = set(metadata.get("input_sources", [])) | {metadata["source"]}
            if any(policy.get("source_permissions", {}).get(source) != "approved" or source in policy["withheld_sources"] for source in dependencies):
                blocked.add(metadata["indicator_id"])
    while True:
        derived = {item["metadata"]["indicator_id"] for items in groups.values() for item in items
                   if any(id in blocked for id in item["metadata"].get("input_indicators", []))}
        if derived <= blocked:
            break
        blocked |= derived
    used_sources = {item["metadata"]["source"] for items in groups.values() for item in items
                    if item["metadata"]["indicator_id"] in allowed}
    if policy.get("include_comex_deliveries"):
        used_sources.add(DELIVERY_SOURCE)
    if not tables or any(file["status"] == "读取失败" and file["source"] in used_sources for file in files):
        raise ValueError("所选来源读取失败；未覆盖已有快照，请先检查本地数据")

    exported, source_dates, withheld, point_count = {}, {}, [], 0
    for category, items in groups.items():
        exported[category] = []
        for item in items:
            m = item["metadata"]
            key = m["indicator_id"]
            if key not in allowed:
                continue
            history = item["history"][-2:] if key in policy["latest_only"] else item["history"]
            history_limit = policy.get("history_limits", {}).get(key)
            if history_limit:
                history = history[-history_limit:]
            metadata = pick(m, METADATA_FIELDS)
            notes = list(item["warnings"])
            reason = policy["withheld_indicators"].get(key)
            if m["source"] in policy["withheld_sources"]:
                reason = reason or "此来源尚未确认可公开，展示数据暂缺"
            dependencies = m.get("input_sources", [m["source"]])
            if key in blocked:
                reason = reason or "相关来源或输入项公开使用尚未确认，静态版不发布该指标及派生值"
            if any(key in policy["withheld_indicators"] for key in m.get("input_indicators", [])):
                reason = "派生指标的输入项尚未获准公开，展示数据暂缺"
            if reason:
                history = []
                metadata.update(status="数据缺失", statuses=["数据缺失"], valid_count=0, missing_count=0,
                                record_count=0, coverage_start=None, coverage_end=None, updated_at=None,
                                delay_days=None, latest_valid_date=None, publication_withheld=True)
                notes = ["数据暂缺：" + reason]
                withheld.append(key)
            elif category == "price":
                metadata["public_use_status"] = "用户已确认公开"
            metadata["published_record_count"] = len(history)
            metadata["published_history"] = "未获准公开，未导出历史" if reason else "最新两期，仅供当前值和环比" if key in policy["latest_only"] else "页面所用完整历史"
            if history_limit and not reason:
                metadata["published_history"] = f"最近{history_limit}个交易观测日，" + ("供延期费方向统计" if key == "au_td_delivery_direction" else "供每日指标及合约明细展示")
            points = [[point["observation_date"], point["value"]] for point in history]
            point_count += len(points)
            exported[category].append({"metadata": metadata, "points": points, "notes": notes})
            source_dates.setdefault(m["source"], []).extend(point[0] for point in points)

    summary = summarize_comex(groups["inventory"], tables)
    comex = pick(summary, ("source", "sheet", "unit", "definition", "duplicate_date_count", "invalid_date_count", "quality"))
    comex["metals"] = {metal: pick(info, ("coverage_start", "coverage_end", "latest_valid_date", "record_count", "valid_record_count",
                                         "missing_fields", "total_check_status", "pledged_exceeds_registered_dates"))
                       for metal, info in summary["metals"].items()}
    # 被禁止公开的库存值不得通过质检详情或派生统计再次泄露。
    if summary["source"] in policy["withheld_sources"] or any(key.startswith("comex_") for key in withheld):
        comex["metals"] = {}
        comex["quality"] = {}

    public_files = []
    for file in files:
        if file["source"] not in source_dates:
            continue
        dates = source_dates[file["source"]]
        public_files.append({"source": file["source"], "coverage_start": min(dates, default=None), "latest_date": max(dates, default=None),
                             "status": "数据缺失" if not dates else file["status"],
                             "warnings": ["相关来源公开使用尚未确认，未导出价格、汇率及派生指标"] if not dates else ["仅发布页面白名单指标，原始文件未发布"]})
        if file["source"] == "COMEX黄金与汇率期货.csv":
            public_files[-1].update(updated_at=file.get("updated_at") if dates else None,
                                    sheets=[pick(sheet, ("sheet", "coverage_start", "coverage_end", "status"))
                                            for sheet in file.get("sheets", [])] if dates else [])
    deliveries = build_deliveries(tables) if policy.get("include_comex_deliveries") else None
    if deliveries and DELIVERY_SOURCE in policy["withheld_sources"]:
        for product in deliveries["contracts"].values():
            product.update(accounts=[], available_months=[], coverage_start=None, coverage_end=None, updated_at=None,
                           warnings=["此来源暂不导出，交割数据暂缺"])
    if deliveries:
        months = [month for product in deliveries["contracts"].values() for month in product["available_months"]]
        delivery_file = next((file for file in files if file["source"] == DELIVERY_SOURCE), {})
        delivery_public = DELIVERY_SOURCE not in policy["withheld_sources"]
        public_files.append({"source": DELIVERY_SOURCE, "coverage_start": min(months, default=None),
                             "latest_date": max(months, default=None), "status": "正常" if months else "数据缺失",
                             "updated_at": delivery_file.get("updated_at") if delivery_public else None,
                             "sheets": [pick(sheet, ("sheet", "coverage_start", "coverage_end", "status"))
                                        for sheet in delivery_file.get("sheets", []) if sheet["sheet"] in ("GC", "MGC")] if delivery_public else [],
                             "warnings": ["仅导出GC/MGC交割图表所需月度机构数据，原始文件未发布"]})
    snapshot = {
        "schema_version": 1, "generated_at": now_iso(), "groups": exported, "files": public_files, "comex": comex,
        "publication": {"status": policy["publication_status"], "indicator_count": sum(map(len, exported.values())),
                        "point_count": point_count, "withheld_indicators": withheld,
                        "notice": "真实数值和历史序列可被访问或下载；不随本机文件自动更新。公开前确认数据及品牌展示权限。"},
    }
    if deliveries is not None:
        snapshot["deliveries"] = deliveries
    if policy.get("include_spot_research") and preserve_spot_research:
        # 定向修复行情时明确保留已发布研究快照，避免研究源结构变更扩大本次发布范围。
        previous = json.loads((ROOT / "展示版/数据/data/snapshot.json").read_text(encoding="utf-8"))
        market = previous.get("spot_market")
        dependencies = ["境内外现价价差_全历史.csv", *policy["spot_research_sources"]]
        if not market or market.get("publication_scope") != "public_only" or any(
            policy["source_permissions"].get(name) != "approved" or name in policy["withheld_sources"] for name in dependencies
        ) or [f'{column["name"]}（{column["unit"]}）' for column in market["columns"]] != policy["spot_research_columns"]:
            raise ValueError("不能保留未获准或不完整的研究快照")
        snapshot["spot_market"] = market
    elif policy.get("include_spot_research"):
        source = "境内外现价价差_全历史.csv"
        dependencies = [source, *policy["spot_research_sources"]]
        if any(policy["source_permissions"].get(name) != "approved" or name in policy["withheld_sources"] for name in dependencies):
            raise ValueError("现价研究相关来源未获准公开；未覆盖快照")
        path = SPOT_RESEARCH_SOURCE
        before = path.read_bytes()
        market = read_spot_market(path, include_columns=set(policy["spot_research_columns"]))
        if before != path.read_bytes():
            raise ValueError("现价研究文件读取期间发生变化；未覆盖快照")
        allowed_columns = set(policy["spot_research_columns"])
        labels = [f'{column["name"]}（{column["unit"]}）' for column in market["columns"]]
        if not allowed_columns.issubset(labels):
            raise ValueError("现价研究获准指标缺失；未覆盖快照")
        selected = [index for index, label in enumerate(labels) if label in allowed_columns]
        if selected[:4] != [0, 1, 2, 3]:
            raise ValueError("现价研究须保留四项研究对象")
        market["columns"] = [market["columns"][index] for index in selected]
        market["points"] = [[row[0], *(row[index + 1] for index in selected)] for row in market["points"]]
        snapshot["spot_market"] = {**market, "publication_scope": "public_only"}
    snapshot["daily_report"] = build_public_report(exported, snapshot["generated_at"])
    snapshot["daily_news"] = public_news(policy)
    # 研报静态结果保持冻结，仅运行export_research.py时更新。
    previous_output = ROOT / "展示版/数据/data/snapshot.json"
    if previous_output.exists():
        research = json.loads(previous_output.read_text(encoding="utf-8")).get("research")
        if research is not None:
            snapshot["research"] = research
    validate_public(snapshot)
    output = ROOT / "展示版" / "数据" / "data" / "snapshot.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    shutil.copyfile(ROOT / "前端" / "public" / "favicon.svg", output.parent.parent / "favicon.svg")
    print(json.dumps({"indicators": snapshot["publication"]["indicator_count"], "points": point_count, "bytes": output.stat().st_size,
                      "files": [{"source": file["source"], "from": file["coverage_start"], "to": file["latest_date"]} for file in public_files],
                      "withheld": withheld}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preserve-spot-research", action="store_true", help="定向发布行情时保留上次已公开的研究快照")
    args = parser.parse_args()
    try:
        export(preserve_spot_research=args.preserve_spot_research)
    except (ValueError, OSError, KeyError) as error:
        print("展示快照生成失败：" + str(error).splitlines()[0], file=sys.stderr)
        sys.exit(1)
