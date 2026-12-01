"""只公开与当前数值相符的上游在岸汇率沿用记录，不导出本机状态文件。"""
import json
import math
from datetime import date

from config import DATA_DIR


def cny_carry_records(values, path=None):
    path = path or DATA_DIR.parent / "state" / "barchart_fx_1530_metadata.json"
    if not path.exists():
        return {}
    records = json.loads(path.read_text(encoding="utf-8-sig")).get("usdcny_carried_records", {})
    result = {}
    for day, record in records.items():
        value = values.get(day)
        if value is None or not math.isclose(float(value), float(record["value"]), rel_tol=0, abs_tol=1e-9):
            continue
        source_day = record["source_observation_date"]
        if date.fromisoformat(source_day) >= date.fromisoformat(day):
            raise ValueError("在岸汇率沿用来源日期无效")
        result[day] = {"source_observation_date": source_day, "value": float(record["value"])}
    return result


def carry_note(day, record):
    return f"{day} 在岸CNY沿用 {record['source_observation_date']} 的 {record['value']:.4f}；涉及CNY的价差和溢价使用该沿用值，非当日新报价。"


def annotate_cny(item, records):
    dates = {point["observation_date"] for point in item["history"] if point["value"] is not None}
    matched = {day: record for day, record in records.items() if day in dates}
    if matched:
        item["metadata"]["cny_carried_records"] = matched
        item["warnings"] = [text.replace("不前值填充", "展示层不另行前值填充（上游授权沿用见日期说明）").replace("不插值或前值填充", "展示层不另行插值或前值填充（上游授权沿用见日期说明）") for text in item["warnings"]]
        item["warnings"].extend(carry_note(day, record) for day, record in sorted(matched.items()))
        item["latest"].update(item["metadata"])
