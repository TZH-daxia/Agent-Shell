"""任务接口定义的数据访问层：默认使用 backend/data/tasks.json。

将来换数据库时只需替换本模块（保持 load_tasks / save_tasks / get_task / new_task_id 语义）。
"""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any

from app.config import DATA_DIR, TASKS_FILE
from app.domain.models import normalize_task

_lock = threading.Lock()


def _default_tasks() -> list[dict[str, Any]]:
    return [
        {
            "id": "order_query",
            "name": "订单查询",
            "description": "根据订单号或手机号查询订单状态与物流进度。",
            "keywords": ["订单", "快递", "物流", "发货", "到哪了", "查订单"],
            "mock": True,
            "method": "GET",
            "url": "",
            "headers": {},
            "content_type": "json",
            "mock_response": {
                "order_no": "{{order_no}}",
                "status": "运输中",
                "carrier": "顺丰速运",
                "tracking_no": "SF1392018842",
                "latest": "快件已到达【杭州转运中心】，预计 1 天内送达",
                "items": [{"name": "无线降噪耳机", "qty": 1}],
                "amount": 399.0,
            },
            "fields": [
                {
                    "name": "order_no",
                    "label": "订单号",
                    "type": "string",
                    "required": True,
                    "question": "请提供您的订单号（例如 SF12345678）。",
                    "example": "SF12345678",
                },
                {
                    "name": "phone",
                    "label": "手机号",
                    "type": "string",
                    "required": False,
                    "question": "如果方便，也请提供下单手机号，方便核对身份。",
                    "example": "13800138000",
                },
            ],
            "enabled": True,
        },
        {
            "id": "refund_apply",
            "name": "退货退款申请",
            "description": "为已支付的订单提交退货退款申请，需要订单号、退款原因和退款金额。",
            "keywords": ["退款", "退货", "退钱", "不要了", "申请售后"],
            "mock": True,
            "method": "POST",
            "url": "",
            "headers": {},
            "content_type": "json",
            "mock_response": {
                "refund_no": "RF20270101001",
                "order_no": "{{order_no}}",
                "amount": "{{amount}}",
                "reason": "{{reason}}",
                "audit_status": "已提交审核",
                "estimate": "审核通过后 1-3 个工作日内原路退回",
            },
            "fields": [
                {
                    "name": "order_no",
                    "label": "订单号",
                    "type": "string",
                    "required": True,
                    "question": "请提供需要退款的订单号（例如 SF12345678）。",
                    "example": "SF12345678",
                },
                {
                    "name": "reason",
                    "label": "退款原因",
                    "type": "string",
                    "required": True,
                    "question": "请简单说明退款原因（如：质量问题、拍错了、不想要了）。",
                    "example": "质量问题",
                },
                {
                    "name": "amount",
                    "label": "退款金额",
                    "type": "number",
                    "required": True,
                    "question": "请提供申请退款的金额（元）。",
                    "example": "399",
                },
            ],
            "enabled": True,
        },
        {
            "id": "store_appointment",
            "name": "门店预约",
            "description": "预约到店体验或维修服务，需要留下姓名、手机号、到店时间。",
            "keywords": ["预约", "到店", "门店", "维修", "体验"],
            "mock": True,
            "method": "POST",
            "url": "",
            "headers": {},
            "content_type": "json",
            "mock_response": {
                "appointment_no": "AP2027010188",
                "store": "杭州西湖旗舰店",
                "name": "{{name}}",
                "phone": "{{phone}}",
                "time": "{{time}}",
                "tips": "请提前 10 分钟到店，凭预约号在服务台登记",
            },
            "fields": [
                {
                    "name": "name",
                    "label": "姓名",
                    "type": "string",
                    "required": True,
                    "question": "请告诉我您的称呼。",
                    "example": "张先生",
                },
                {
                    "name": "phone",
                    "label": "手机号",
                    "type": "string",
                    "required": True,
                    "question": "请提供您的手机号，用于接收预约通知。",
                    "example": "13800138000",
                },
                {
                    "name": "time",
                    "label": "到店时间",
                    "type": "string",
                    "required": True,
                    "question": "您希望预约到店的时间是？（如：明天下午 3 点）",
                    "example": "明天下午 3 点",
                },
            ],
            "enabled": True,
        },
        {
            "id": "report_export",
            "name": "报表导出",
            "description": "按报表类型导出数据报表：先创建导出任务，再等待生成完成，最后取回下载链接。",
            "keywords": ["导出", "报表", "下载", "数据报告", "生成报表"],
            "fields": [
                {
                    "name": "report_type",
                    "label": "报表类型",
                    "type": "string",
                    "required": True,
                    "question": "请说明您要导出哪种报表（如：订单报表、库存报表）。",
                    "example": "订单报表",
                },
                {
                    "name": "date",
                    "label": "统计日期",
                    "type": "string",
                    "required": False,
                    "question": "如果有需要，也可以告诉我统计日期（如：2027-01-01）。",
                    "example": "2027-01-01",
                },
            ],
            "steps": [
                {
                    "key": "create_job",
                    "name": "创建导出任务",
                    "type": "request",
                    "mock": True,
                    "method": "POST",
                    "url": "",
                    "headers": {},
                    "content_type": "json",
                    "mock_response": {
                        "job_id": "JOB-20270101-001",
                        "status": "queued",
                        "report_type": "{{report_type}}",
                    },
                    "fields": ["report_type", "date"],
                    "params": {},
                    "interval_ms": 2000,
                    "timeout_s": 120,
                    "progress_path": "",
                    "until": None,
                    "fail_when": None,
                },
                {
                    "key": "poll_job",
                    "name": "查询生成进度",
                    "type": "poll",
                    "mock": True,
                    "method": "GET",
                    "url": "",
                    "headers": {},
                    "content_type": "json",
                    "mock_response": {
                        "job_id": "{{steps.create_job.response.job_id}}",
                        "status": "done",
                        "progress": 100,
                    },
                    "fields": [],
                    "params": {},
                    "interval_ms": 2000,
                    "timeout_s": 120,
                    "progress_path": "progress",
                    "until": {"path": "status", "op": "in", "value": ["done"]},
                    "fail_when": {"path": "status", "op": "in", "value": ["failed", "canceled"]},
                },
                {
                    "key": "get_result",
                    "name": "获取导出结果",
                    "type": "request",
                    "mock": True,
                    "method": "GET",
                    "url": "",
                    "headers": {},
                    "content_type": "json",
                    "mock_response": {
                        "report_type": "{{report_type}}",
                        "job_id": "{{steps.create_job.response.job_id}}",
                        "status": "success",
                        "file_name": "{{report_type}}-20270101.xlsx",
                        "download_url": "https://cdn.example.com/reports/JOB-20270101-001.xlsx",
                        "valid_until": "2027-01-08",
                    },
                    "fields": ["report_type"],
                    "params": {},
                    "interval_ms": 2000,
                    "timeout_s": 120,
                    "progress_path": "",
                    "until": None,
                    "fail_when": None,
                },
            ],
            "enabled": True,
        },
    ]


def load_tasks() -> list[dict[str, Any]]:
    with _lock:
        if not TASKS_FILE.exists():
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            tasks = [normalize_task(t) for t in _default_tasks()]
            TASKS_FILE.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf-8")
            return tasks
        try:
            data = json.loads(TASKS_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                return []
            return [normalize_task(t) for t in data if isinstance(t, dict)]
        except Exception:
            return []


def save_tasks(tasks: list[dict[str, Any]]) -> None:
    with _lock:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = TASKS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(TASKS_FILE)


def get_task(task_id: str) -> dict[str, Any] | None:
    for t in load_tasks():
        if t.get("id") == task_id:
            return t
    return None


def list_enabled_tasks() -> list[dict[str, Any]]:
    return [t for t in load_tasks() if t.get("enabled", True)]


def new_task_id() -> str:
    return "task_" + uuid.uuid4().hex[:8]
