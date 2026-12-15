"""美债总额与金债比，沿用工作簿中的日值和季度末值。"""
import pandas as pd

SOURCE = "美债总额和金债比.xlsx"
SHEET = "金债比"


def add_gold_debt_indicators(builder):
    table = builder.tables.get((SOURCE, SHEET))
    frame = table.frame.copy() if table else pd.DataFrame(columns=["日期"])
    if "日期" in frame.columns:
        frame["日期"] = pd.to_datetime(frame["日期"], errors="coerce")
        frame = frame.loc[frame["日期"].notna()].sort_values("日期").copy()

    debt_values = pd.to_numeric(frame["美债总额（美元）"], errors="coerce") if "美债总额（美元）" in frame else pd.Series(float("nan"), index=frame.index)
    debt_values = debt_values.where(debt_values.gt(0)) / 1_000_000_000_000
    builder.add("central-bank", "us_treasury_total_debt", "美债总额", "万亿美元", "日度", SOURCE, SHEET,
                column="美债总额（美元）", frame=frame, values=debt_values,
                source_reference="https://fiscaldata.treasury.gov/datasets/debt-to-the-penny/",
                method="工作簿美债总额美元值÷1万亿美元",
                warnings=["来源：美国财政部 Debt to the Penny；沿用工作簿日期和余额，单位换算为万亿美元。"])

    ratio_frame = frame.loc[pd.to_numeric(frame.get("金债比（%）"), errors="coerce").notna()].copy() if "金债比（%）" in frame else frame.iloc[0:0].copy()
    ratio_values = pd.to_numeric(ratio_frame["金债比（%）"], errors="coerce") * 100 if "金债比（%）" in ratio_frame else []
    builder.add("central-bank", "gold_debt_ratio", "金债比", "%", "季度", SOURCE, SHEET,
                column="金债比（%）", frame=ratio_frame, values=ratio_values,
                source_reference="https://fiscaldata.treasury.gov/datasets/debt-to-the-penny/",
                method="沿用工作簿金债比公式缓存值，并按百分比格式显示",
                warnings=["金债比仅在工作簿有值的季度末展示；比例小数换算为百分数，不补值或移日。",
                          "黄金储备按其原始披露日期匹配；工作簿注明金价缺口时季度末取此前最近有效值。"])
