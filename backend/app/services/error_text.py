"""Whitelist error formatting for user-visible responses and persisted plan errors.

Third-party exceptions can contain request URLs, signed query parameters, cookies, account
names or local paths.  Those raw strings must never reach the UI, the database plan error
field or logs.  Callers translate exceptions to stable codes plus a short neutral message.
"""
from __future__ import annotations

import re

SAFE_CODES = {
    "ESTIMATE_STALE": "确认后采集范围发生变化，请重新预估",
    "EMPTY_DM_BATCH_FOR_GAP": "DM 返回空业务数据，当前券保持失败可重试",
    "INCOMPLETE_DM_VALUATIONS_FOR_GAP": "DM 返回值有缺失日期，未标记完成",
    "INCOMPLETE_WIND_IB_FOR_GAP": "Wind 银行间量价存在未确认日期，未标记完成",
    "INCOMPLETE_WIND_OUTSTANDING_FOR_GAP": "Wind 存量存在未确认日期，未标记完成",
    "EMPTY_BATCH_FOR_GAP": "请求来源未返回有效业务数据，未标记完成",
    "UNVERIFIED_NEW_BOND": "新券身份未经确认，无法采集",
    "NO_BUSINESS_ROWS_FOR_NEW_BOND": "未取得业务数据，未写入空壳主档，可稍后重查",
    "OFFLINE_SOURCE_FORBIDDEN_IN_RELEASE": "正式安装包禁止启用测试假源",
    "DMAuthRequiredError": "DM 需要人工验证或会话已过期",
    "WindUnavailableError": "Wind 驱动不可用",
    "WindDriverUnavailableError": "Wind 驱动不可用",
    "WindControlError": "Wind 正控失败",
    "WIND_DRIVER_UNAVAILABLE": "Wind 驱动存在但未通过就绪校验，未降级",
    "DM_PERMISSION_DENIED": "当前 DM 账号没有该项业务数据权限，已停止并保留断点",
    "IDENTITY_CONFLICT_COM_UNI_CODE": "确认发行人与实际返回的发行人唯一编号不一致，零写入",
    "IDENTITY_CONFLICT_BOND_UNI_CODE": "确认债券与实际返回的债券唯一编号不一致，零写入",
    "WIND_DRIVER_ABSENT_FOR_GAP": "仅补 Wind 缺口但本机无可用 Wind 驱动，缺口保留未变更",
    "PlanStateError": "方案状态已变化，请刷新后重试",
    "PlanConflictError": "已有未完成的导入方案",
    "TimeoutError": "外部源响应超时",
    "RuntimeError": "采集失败，可重试",
    "ValueError": "数据契约校验失败",
}


def safe_error(exc: BaseException | str, *, fallback: str = "采集或校验失败，可重试") -> str:
    """Return only a whitelisted code/message; never echo raw exception text."""
    name = exc if isinstance(exc, str) else type(exc).__name__
    text = str(exc or "")
    for code in SAFE_CODES:
        if text.startswith(code) or name == code:
            return code
    # Provider/kernel DmError codes are already whitelisted constants.
    if re.fullmatch(r"[A-Z][A-Z0-9_]{2,40}", name):
        return name
    return fallback
