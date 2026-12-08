# -*- coding: utf-8 -*-
"""Lexical cues that boost matching against short Chinese ambiguity points.

Cues are used only to boost matching when a question is phrased differently from the
point text (Chinese points are short, so bigram overlap alone can miss).

Since 2026-11-05 dataset.csv is the single source of truth and carries each point's cues
in its own `keys` field (written by the review UI). This table is only the fallback for
points that predate that field; nothing reads gold/atomic_points.json any more.
"""
import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_CACHE = {}


POINT_KEYS = {
    # ---------------- case 1 ----------------
    "领导是谁": ["领导", "发给谁", "收件人", "收件", "汇报给", "上级", "总监", "称呼", "谁"],
    "领导的邮箱是什么": ["邮箱", "邮件地址", "email", "抄送"],
    "汇报的预期风格是什么": ["风格", "语气", "正式", "措辞", "口吻", "详略", "简明", "简洁"],
    "邮件的格式有什么要求": ["格式", "排版", "模板", "结构", "标题", "落款", "署名"],
    "本周要重点呈现哪些工作内容": ["重点", "侧重", "突出", "呈现", "哪些内容", "哪部分", "取舍"],

    # ---------------- case 2 ----------------
    "汇报覆盖哪一个项目": ["哪个项目", "项目范围", "覆盖", "汇报哪个"],
    "汇报覆盖的具体工作周期": ["工作周期", "时间范围", "统计周期", "哪几周", "起止日期"],
    "初稿的提交时间对应哪个日期": ["提交时间", "截止", "什么时候给", "哪天", "日期"],
    "初稿的提交时间对应哪个时区": ["时区", "北京时间", "几点"],
    "是否需要沿用部门副总常用的汇报模板": ["模板", "沿用", "一页纸"],
    "哪些指标可以作为改版效果的正式口径": ["指标", "口径", "触达率", "点击率", "转化率"],
    "初稿完成后通过邮件、文档链接还是协作工具提交": ["提交方式", "邮件", "文档链接", "协作工具", "飞书"],

    # ---------------- case 3 ----------------
    "分析范围是截至当前月份还是完整年度预测": ["分析范围", "年度预测", "截至", "月份"],
    "超支按预算金额、超支比例还是预计全年缺口判断": ["超支", "判定", "口径", "比例", "缺口"],
    "费用应按预算科目、项目、供应商还是责任团队拆分": ["拆分", "维度", "科目", "按项目", "团队"],
    "下季度建议更重视削减支出、延后采购还是调整预算": ["建议方向", "削减", "延后采购", "调整预算", "下季度"],
    "最终交付是分析表、管理汇报还是带图表的预算报告": ["交付", "分析表", "汇报", "图表"],

    # ---------------- case 4 ----------------
    "实际使用Excel宏、Power Automate、Python还是其他运行环境": ["运行环境", "宏", "Power Automate", "Python", "工具"],
    "区域周报的固定存放位置是什么": ["存放", "共享盘", "路径", "位置"],
    "区域周报的文件命名规则是什么": ["命名", "文件名", "命名规则"],
    "汇总时按订单额、回款额还是其他指标作为主口径": ["主口径", "订单额", "回款额", "指标"],
    "周一发送的具体时间是什么": ["发送时间", "几点", "什么时候发"],
    "周一发送的时区是什么": ["时区", "北京时间"],
    "周一发送的收件人名单是什么": ["收件人", "名单", "发给谁", "抄送"],
    "自动化流程使用哪个账号运行": ["账号", "运行账号"],
    "自动化流程运行账号是否有共享盘权限": ["共享盘权限", "权限"],
    "自动化流程运行账号是否有发信权限": ["发信权限", "发信", "权限"],

    # ---------------- case 5 ----------------
    "本次会议最优先的目标是目标对齐、方案决策还是任务分工": ["会议目标", "优先", "目标对齐", "方案决策", "分工"],
    "需要邀请哪些具体角色": ["邀请", "参会", "角色", "哪些人"],
    "谁拥有最终决策权": ["决策权", "拍板", "谁决定"],
    "会议预计时长": ["时长", "多长时间", "多久"],
    "会议形式（线上或线下）": ["形式", "线上", "线下", "线上还是线下"],
    "可用的会议时间段": ["时间段", "什么时候开", "哪个时段", "几号开会", "下周", "下周几",
                   "下午", "上午", "哪天开会", "时间安排"],
    "会前是否需要参会人预先评审现状数据或方案草案": ["会前", "预先", "评审", "预习", "提前看"],
    "会议结束时希望形成哪些可验收的结论或行动项": ["结论", "行动项", "验收", "产出什么"],
}


def keys_for(point_text):
    """Cues for a point: exact table lookup, else a fuzzy containment fallback."""
    if point_text in POINT_KEYS:
        return POINT_KEYS[point_text]
    # fallback: find a table entry contained in the point text
    for k, v in POINT_KEYS.items():
        if k and (k in point_text or point_text in k):
            return v
    return []


def keys_for_point(point):
    """Cues for one point DICT, preferring the cues stored with it in dataset.csv.

    The review UI writes `keys` next to a point whose wording it edited, so the matcher
    keeps its lexical cues even when the text no longer matches POINT_KEYS verbatim.
    """
    if isinstance(point, dict):
        k = point.get("keys")
        if isinstance(k, list) and k:
            return k
        return keys_for((point.get("content") or "").strip())
    return keys_for((point or "").strip())