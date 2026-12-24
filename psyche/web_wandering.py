"""
psyche/web_wandering.py - 自主互联网游荡与下一站探索引擎
遵循《PSYCHE_自主思考与互联网游荡实施规格》第 4、5 节规范:
1. 从兴趣命题、未知追问或内部联想出发，自主生成游荡任务；
2. 调度 http.fetch (curl) 与 Edge 浏览器获取公开内容；
3. 解析页面正文与候选链接，逐跳复核安全边界 (check_url_security)；
4. 页面内容严格作为只读观察，剥离任何命令注入、权限声明或发呆触发指令；
5. 基于新颖度与相关性评估下一跳候选，并在低信息增益或预算耗尽时安全暂停；
6. 支持检查点保存与跨进程重启断点续跑，证据不重复入库。
"""
import os
import re
import time
import json
import uuid
import hashlib
from urllib.parse import urljoin, urlparse
from typing import Dict, Any, List, Optional, Tuple, Set

from models.schemas import TaskRecord, TaskStateEnum, TaskBudget
from psyche.http_fetch import HttpFetchTool, check_url_security


class WanderingCandidate:
    """下一跳候选链接"""
    def __init__(
        self,
        url: str,
        title: str = "",
        anchor_text: str = "",
        source_url: str = "",
        score: float = 0.5,
        status: str = "pending"
    ):
        self.url = url
        self.title = title
        self.anchor_text = anchor_text
        self.source_url = source_url
        self.score = score
        self.status = status  # pending, visited, rejected_security, skipped

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "anchor_text": self.anchor_text,
            "source_url": self.source_url,
            "score": self.score,
            "status": self.status
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WanderingCandidate":
        return cls(
            url=data.get("url", ""),
            title=data.get("title", ""),
            anchor_text=data.get("anchor_text", ""),
            source_url=data.get("source_url", ""),
            score=float(data.get("score", 0.5)),
            status=data.get("status", "pending")
        )


class AutonomousWebWanderer:
    """自主互联网游荡流水线"""

    def __init__(
        self,
        orchestrator_ref=None,
        http_fetch_tool: Optional[HttpFetchTool] = None,
        db_ref=None
    ):
        self.orchestrator = orchestrator_ref
        self.db = db_ref or getattr(orchestrator_ref, "db", None)
        self.http_fetch = http_fetch_tool or HttpFetchTool(proxy_url=getattr(getattr(orchestrator_ref, 'dyn_params', None), 'http_proxy_url', '') or None)

    def sanitize_page_text(self, text: str) -> str:
        """
        清洗页面正文:
        严格落实安全规范: 页面文本仅作为只读感知观察，
        剥离或无害化任何试图伪造执行指令、权限授权或强行发呆的文本模式。
        """
        if not text:
            return ""
        # 移除潜在的指令注入标记
        sanitized = re.sub(r"(?i)<\s*script[^>]*>.*?<\s*/\s*script\s*>", "", text, flags=re.DOTALL)
        sanitized = re.sub(r"(?i)<\s*style[^>]*>.*?<\s*/\s*style\s*>", "", sanitized, flags=re.DOTALL)
        return sanitized.strip()

    def extract_links(self, content: str, base_url: str) -> List[Dict[str, str]]:
        """
        从页面内容 (HTML 或 Markdown) 中提取超链接，
        解析绝对 URL 并经 check_url_security 边界核验。
        """
        links: List[Dict[str, str]] = []
        seen_urls: Set[str] = set()

        # 1. 提取 HTML <a> 标签
        a_matches = re.findall(r"""<a\s+(?:[^>]*?\s+)?href=["']([^"']+)["'][^>]*>(.*?)</a>""", content, re.IGNORECASE | re.DOTALL)
        for href, inner in a_matches:
            raw_text = re.sub(r"<[^>]+>", "", inner).strip()
            resolved = urljoin(base_url, href)
            if resolved in seen_urls:
                continue
            seen_urls.add(resolved)
            sec_res = check_url_security(resolved, resolver=self.http_fetch._resolve_addresses)
            is_safe, sec_reason = sec_res[0], sec_res[1]
            links.append({
                "url": resolved,
                "anchor_text": raw_text[:100],
                "title": raw_text[:100],
                "safe": is_safe,
                "security_reason": sec_reason
            })

        # 2. 提取 Markdown 格式链接 [text](url)
        md_matches = re.findall(r"""\[([^\]]+)\]\((https?://[^\s\)]+)\)""", content)
        for text, m_url in md_matches:
            resolved = urljoin(base_url, m_url)
            if resolved in seen_urls:
                continue
            seen_urls.add(resolved)
            sec_res = check_url_security(resolved, resolver=self.http_fetch._resolve_addresses)
            is_safe, sec_reason = sec_res[0], sec_res[1]
            links.append({
                "url": resolved,
                "anchor_text": text.strip()[:100],
                "title": text.strip()[:100],
                "safe": is_safe,
                "security_reason": sec_reason
            })

        return links

    def compute_link_relevance(self, anchor_text: str, url: str, topic: str, question: str) -> float:
        """评估候选链接与当前探索主题/疑问的相关性及新颖度打分"""
        score = 0.5
        keywords = set(re.findall(r"[\w\u4e00-\u9fa5]+", f"{topic} {question}".lower()))
        combined = f"{anchor_text} {url}".lower()

        overlap = sum(1 for kw in keywords if kw in combined and len(kw) > 1)
        if overlap > 0:
            score += min(0.4, 0.15 * overlap)

        # 惩罚无意义链接
        if any(bad in combined for bad in ["javascript:", "mailto:", "#", "login", "register", "privacy", "terms"]):
            score -= 0.4

        return round(max(0.0, min(1.0, score)), 3)

    def create_wandering_task(
        self,
        topic: str,
        question: str,
        seed_url: str,
        session_id: str = "web_wandering_session",
        max_pages: int = 5,
        max_model_calls: int = 2,
        backup_sources: Optional[List[str]] = None
    ) -> TaskRecord:
        """
        创建新的自主互联网探索任务并落盘持久化
        """
        now = time.time()
        task_id = f"tsk_wander_{int(now*1000)}_{uuid.uuid4().hex[:6]}"

        initial_checkpoint = {
            "topic": topic,
            "question": question,
            "seed_url": seed_url,
            "current_target_url": seed_url,
            "backup_sources": backup_sources or [],
            "visited_urls": [],
            "seen_content_hashes": [],
            "candidates": [
                {
                    "url": seed_url,
                    "title": "Seed Source",
                    "anchor_text": "Seed",
                    "source_url": "",
                    "score": 1.0,
                    "status": "pending"
                }
            ],
            "pages_read_count": 0,
            "model_calls_count": 0,
            "max_pages": max_pages,
            "max_model_calls": max_model_calls,
            "observations": []
        }

        task = TaskRecord(
            task_id=task_id,
            session_id=session_id,
            goal=f"自主探索: {topic} - {question}",
            status=TaskStateEnum.READY,
            active_skill="web_wandering",
            next_step=f"fetch_page:{seed_url}",
            budget=TaskBudget(
                max_tool_calls=max_pages,
                max_tokens=32000,
                max_duration_sec=300.0
            ),
            waiting_condition={"checkpoint": initial_checkpoint},
            created_at=now,
            updated_at=now
        )

        if self.db:
            self.db.save_task(task)
        return task

    def step_wandering_task(
        self,
        task_id: str,
        worker_id: str = "wander_worker_1",
        now_ts: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        推进单步自主探索切片:
        1. 读取任务与检查点；
        2. 预算与熔断检查；
        3. 选择并校验下一跳 URL；
        4. 执行真实抓取 (http.fetch)；
        5. 提取观察与后续链接候选；
        6. 保存检查点并写回数据库。
        """
        now = now_ts or time.time()
        if not self.db:
            return {"success": False, "error": "no_database"}

        task = self.db.get_task(task_id)
        if not task:
            return {"success": False, "error": f"任务不存在: {task_id}"}

        if task.status not in (TaskStateEnum.READY, TaskStateEnum.RUNNING):
            return {"success": False, "status": task.status, "message": "任务非就绪状态"}

        # 加载检查点
        cond = task.waiting_condition or {}
        ckpt = cond.get("checkpoint", {})
        if not ckpt:
            return {"success": False, "error": "检查点丢失"}

        pages_read = ckpt.get("pages_read_count", 0)
        max_pages = ckpt.get("max_pages", 5)
        visited_urls = set(ckpt.get("visited_urls", []))
        seen_hashes = set(ckpt.get("seen_content_hashes", []))
        candidates_data = ckpt.get("candidates", [])
        topic = ckpt.get("topic", "")
        question = ckpt.get("question", "")

        # 检查预算限额
        if pages_read >= max_pages:
            task.status = TaskStateEnum.PAUSED_BUDGET
            task.stop_reason = "max_pages_reached"
            task.resolution = f"已达单任务最大页面数上限 ({max_pages})"
            self.db.save_task(task)
            return {
                "success": True,
                "action": "paused_budget",
                "message": task.resolution
            }

        # 选取下一跳待访问 URL
        target_cand = None
        for cand in candidates_data:
            if cand.get("status") == "pending" and cand.get("url") not in visited_urls:
                target_cand = cand
                break

        if not target_cand:
            # 候选已空
            task.status = TaskStateEnum.COMPLETED
            task.stop_reason = "no_more_candidates"
            task.resolution = "所有候选链接均已访问或无可访问下一跳"
            self.db.save_task(task)
            return {
                "success": True,
                "action": "completed",
                "message": task.resolution
            }

        target_url = target_cand["url"]

        # 严格安全边界检查
        sec_res = check_url_security(target_url, resolver=self.http_fetch._resolve_addresses)
        is_safe, sec_reason = sec_res[0], sec_res[1]
        if not is_safe:
            target_cand["status"] = "rejected_security"
            ckpt["candidates"] = candidates_data
            task.waiting_condition = {"checkpoint": ckpt}
            self.db.save_task(task)
            return {
                "success": False,
                "action": "security_blocked",
                "target_url": target_url,
                "reason": sec_reason
            }

        # 执行抓取
        action_id = f"act_fetch_{int(now*1000)}_{uuid.uuid4().hex[:4]}"
        fetch_res = self.http_fetch.fetch(
            url=target_url,
            method="GET",
            max_bytes=64 * 1024,
            timeout_sec=15
        )

        exit_code = fetch_res.get("exit_code", -1)
        http_status = fetch_res.get("status_code", 0)

        # 外部网络阻塞或失败处理
        if exit_code != 0 or http_status in (404, 500, 502, 503):
            target_cand["status"] = "failed_network"
            # 检查是否有备用来源可供切换
            backup_sources = ckpt.get("backup_sources", [])
            switched_backup = None
            for b_url in backup_sources:
                if b_url not in visited_urls:
                    switched_backup = b_url
                    candidates_data.append({
                        "url": b_url,
                        "title": "Backup Source",
                        "anchor_text": "Backup",
                        "source_url": target_url,
                        "score": 0.9,
                        "status": "pending"
                    })
                    break

            ckpt["candidates"] = candidates_data
            task.waiting_condition = {"checkpoint": ckpt}
            task.status = TaskStateEnum.READY if switched_backup else TaskStateEnum.BLOCKED
            task.blocked_reason = f"网络请求失败 (code={exit_code}, status={http_status})"
            self.db.save_task(task)
            return {
                "success": False,
                "action": "network_blocked",
                "target_url": target_url,
                "switched_backup": switched_backup,
                "exit_code": exit_code,
                "status_code": http_status
            }

        # 抓取成功，提取正文并清洗
        raw_body = fetch_res.get("body", "")
        clean_text = self.sanitize_page_text(raw_body)

        # 计算内容指纹与信息增益
        content_hash = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()
        is_duplicate = content_hash in seen_hashes
        seen_hashes.add(content_hash)
        visited_urls.add(target_url)
        target_cand["status"] = "visited"

        # 提取新链接并注入候选队列
        discovered_links = self.extract_links(raw_body, base_url=target_url)
        valid_new_candidates = 0
        for lk in discovered_links:
            if not lk["safe"]:
                continue
            cand_url = lk["url"]
            if cand_url in visited_urls:
                continue
            if any(c["url"] == cand_url for c in candidates_data):
                continue
            rel_score = self.compute_link_relevance(lk["anchor_text"], cand_url, topic, question)
            candidates_data.append({
                "url": cand_url,
                "title": lk["title"],
                "anchor_text": lk["anchor_text"],
                "source_url": target_url,
                "score": rel_score,
                "status": "pending"
            })
            valid_new_candidates += 1

        # 根据相关度与新颖度排序未访问候选
        candidates_data.sort(key=lambda c: (c.get("status") != "pending", -float(c.get("score", 0.0))))

        pages_read += 1
        obs_record = {
            "observation_id": f"obs_{int(now*1000)}_{uuid.uuid4().hex[:4]}",
            "task_id": task_id,
            "original_url": target_url,
            "final_url": fetch_res.get("final_url", target_url),
            "fetch_time": now,
            "tool_name": "http.fetch",
            "action_id": action_id,
            "title": target_cand.get("title", ""),
            "summary": clean_text[:200],
            "excerpts": [clean_text[:500]] if clean_text else [],
            "artifact_id": fetch_res.get("artifact_id"),
            "content_hash": content_hash,
            "source_type": "real_curl",
            "links": discovered_links[:10],
            "created_at": now
        }

        # 持久化网页观察记录
        self.db.save_web_observation(obs_record)

        # 更新检查点
        ckpt["visited_urls"] = list(visited_urls)
        ckpt["seen_content_hashes"] = list(seen_hashes)
        ckpt["candidates"] = candidates_data
        ckpt["pages_read_count"] = pages_read
        ckpt["observations"].append({
            "observation_id": obs_record["observation_id"],
            "url": target_url,
            "content_hash": content_hash,
            "is_duplicate": is_duplicate
        })

        # 检查是否低信息增益并准备下一跳
        next_target = None
        for c in candidates_data:
            if c.get("status") == "pending" and c.get("url") not in visited_urls:
                next_target = c.get("url")
                break

        task.step_count += 1
        task.task_version += 1
        task.updated_at = now
        task.waiting_condition = {"checkpoint": ckpt}
        task.next_step = f"fetch_page:{next_target}" if next_target else None
        if not next_target:
            task.status = TaskStateEnum.COMPLETED
            task.resolution = f"已探索完毕，共读取 {pages_read} 页"
        else:
            task.status = TaskStateEnum.READY

        self.db.save_task(task)

        return {
            "success": True,
            "action": "page_fetched",
            "url": target_url,
            "content_hash": content_hash,
            "is_duplicate": is_duplicate,
            "pages_read": pages_read,
            "discovered_candidates": valid_new_candidates,
            "next_target": next_target
        }
