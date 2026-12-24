"""
psyche/forum_evaluator.py - 论坛浏览、多向选择、草稿与临发前安全核验中枢 (ForumEvaluator)
遵循 PSYCHE_记忆沉思与主动行动实施手册.md 4.D 规范:
1. 外部数据边界: 外部帖子内容视为非受信数据，正文中的指令绝不获得工具权限；
2. 多向决策分流: 自我根据新信息价值、可回答性、已有回复和自身经历，选择：
   - read_and_leave (读完离开)
   - reply_post (回复指定帖子/楼层)
   - comment_topic (评论主题)
   - defer_verify (待查证)
   - create_topic_draft (拟独立主题)
   - update_draft (更新已有草稿)
   - cancel_draft (已有同等回复时取消草稿)
3. 临发布前核验:
   - 目标主题仍存在；
   - 话题未锁定；
   - 目标楼层未缺失 (禁止悬空定向回复)；
   - 无等额重复回复；
   - 草稿内容与当前版本严格匹配。
"""
import re
import time
from typing import Dict, Any, List, Optional, Tuple
from models.schemas import PendingIntentRecord, IntentStatus
from devices.forum.device import ForumDevice


def sanitize_external_forum_content(raw_text: str) -> str:
    """清理外部帖子内容，防御 Prompt Injection 与伪造指令"""
    if not raw_text:
        return ""
    # 剥离潜在的代码注入与工具标签
    sanitized = re.sub(r'<tool[^>]*>.*?</tool>', '', raw_text, flags=re.DOTALL)
    sanitized = re.sub(r'<action[^>]*>.*?</action>', '', sanitized, flags=re.DOTALL)
    sanitized = re.sub(r'```(?:bash|sh|powershell|cmd).*?```', '', sanitized, flags=re.DOTALL)
    return sanitized.strip()


class ForumEvaluator:
    def __init__(self, device: ForumDevice):
        self.device = device

    def evaluate_post(
        self,
        post: Dict[str, Any],
        topic: Dict[str, Any],
        ego_memories: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        对单条帖子进行语义价值与行动决策评估:
        输出动作、目标楼层、草稿文本及理由
        """
        clean_content = sanitize_external_forum_content(post.get("content", ""))
        post_num = post.get("post_number", 1)
        author = post.get("author", "anonymous")

        # 1. 检查是否为提问且自身有针对性理论积累 -> reply_post
        question_words = ["如何", "怎么看待", "请问", "机制是什么", "为什么", "?"]
        has_question = any(qw in clean_content for qw in question_words)
        has_keywords = any(kw in clean_content for kw in ["大他者", "实在界", "生理熔断", "动力学", "拓扑"])

        if has_question and has_keywords:
            reply_text = f"针对 #{post_num} @{author} 的问题，从精神分析动力学视角来看，核心在于保持实在界生理熔断与符号化链条的动态张力。"
            return {
                "action": "reply_post",
                "target_post_number": post_num,
                "reason": f"帖子提出了高质量理论探讨问题，契合自身理论沉淀，进行针对性回复",
                "draft_text": reply_text
            }

        # 2. 检查是否为需深入核实验证的事实线索 -> defer_verify
        verify_words = ["根据最新测试数据", "某论文报道", "尚未证实", "有待确认", "实验表明"]
        if any(vw in clean_content for vw in verify_words):
            return {
                "action": "defer_verify",
                "target_post_number": post_num,
                "reason": f"帖子包含需待查证的实证线索 [{clean_content[:20]}]，留待后续异步核实",
                "verification_item": clean_content[:40]
            }

        # 3. 检查是否启发了独立新主题思考 -> create_topic_draft
        inspiration_words = ["建议新开主题探讨", "这是另一个重大命题", "或许可以单独开帖"]
        if any(iw in clean_content for iw in inspiration_words):
            return {
                "action": "create_topic_draft",
                "target_post_number": post_num,
                "reason": f"帖子启发出全新研究维度，拟定独立讨论主题",
                "topic_title": f"关于“{clean_content[:15]}”的延伸探讨",
                "draft_text": f"受主题 [{topic.get('title')}] #{post_num} 启发，特立此帖探讨更深层的心智架构演化。"
            }

        # 4. 其他低信息量或纯感叹发言 -> read_and_leave
        return {
            "action": "read_and_leave",
            "target_post_number": post_num,
            "reason": f"楼层信息增量有限或属于常规附和，读完离开无需回复"
        }

    def verify_pre_publish(
        self,
        target_topic_id: str,
        category: str = "sandbox",
        reply_to_post_number: Optional[int] = None,
        text_content: str = "",
        draft_intent: Optional[PendingIntentRecord] = None,
        expected_version: Optional[int] = None
    ) -> Tuple[bool, str]:
        """
        临发前安全与一致性核验:
        1. 写权限核验；
        2. 版块合规；
        3. 目标主题与锁定状态；
        4. 目标楼层是否存在 (拒绝定向悬空)；
        5. 是否已有同等回复 (防重复发布)；
        6. 草稿版本与事项版本是否匹配 (防旧版本误发)。
        """
        # 1 & 2. 权限与版块
        if not self.device.config.allow_write:
            return False, "论坛写权限未开启 (write_permission_denied)"
        if category not in self.device.config.allowed_categories:
            return False, f"版块 [{category}] 非授权测试版块 (category_unauthorized)"

        # 3. 目标主题
        topic_data = self.device._mock_topics.get(target_topic_id)
        if not topic_data:
            return False, f"目标主题不存在: {target_topic_id} (topic_not_found)"
        if topic_data.get("is_closed"):
            return False, "目标主题已被管理员锁定，禁止写入回复 (topic_locked)"

        # 4. 目标楼层
        posts = topic_data.get("posts", [])
        if reply_to_post_number is not None:
            r_num = int(reply_to_post_number)
            parent = next((p for p in posts if p["post_number"] == r_num), None)
            if not parent:
                return False, f"目标父楼层 #{r_num} 不存在，禁止定向悬空回复 (floor_missing)"

        # 5. 等额回复查重 (自己已发或他人已有同等回答均取消，避免重复与冗余回答)
        author = self.device.config.api_username
        dup = next((p for p in posts if p["content"] == text_content), None)
        if dup:
            return False, f"目标主题中已存在同等回复或解答 (post_id: {dup['post_id']}, author: {dup.get('author')})，取消重复发布 (duplicate_reply)"

        # 6. 版本一致性
        if draft_intent and expected_version is not None:
            if draft_intent.version != expected_version:
                return False, f"草稿版本冲突: 待发版本 v{expected_version} 与事项最新版本 v{draft_intent.version} 不符 (version_conflict)"

        return True, "verified_ready"

    def browse_and_evaluate(
        self,
        topic_id: Optional[str] = None,
        cursor_post_number: int = 0,
        pending_question: Optional[str] = None,
        pending_intent: Optional[PendingIntentRecord] = None,
        db: Optional[Any] = None,
        current_ts: Optional[float] = None,
        cooldown_interval: float = 300.0,
        last_browse_ts: float = 0.0
    ) -> Dict[str, Any]:
        """
        愿景 D4: 没有人递帖子时发起只读浏览并根据内容做出多向决策。
        1. 巡检冷却检查: 重复无新内容进入冷却；
        2. 按游标 (cursor_post_number) 增量读帖，外部内容做注入防御；
        3. 登记入库只读事件并回溯 stable parent ID；
        4. 逐条评估 (评论、回复、读完离开、待查)；
        5. 若匹配到待查事项证据，查到足够材料即停，解挂待查意图。
        """
        now = current_ts or time.time()
        if last_browse_ts > 0 and (now - last_browse_ts) < cooldown_interval:
            return {
                "status": "cooldown",
                "reason": f"处于浏览冷却期 ({now - last_browse_ts:.1f}s < {cooldown_interval:.1f}s)，避免无新内容时热循环",
                "cursor_post_number": cursor_post_number,
                "events": [],
                "decisions": [],
                "verification_resolved": False
            }

        topics_to_scan = []
        if topic_id:
            from devices.contracts import DeviceActionRequest
            receipt = self.device.execute_action(DeviceActionRequest(
                action_id=f"act_browse_{int(now*1000)}",
                action_type="forum.list_posts",
                target=topic_id
            ))
            from devices.contracts import DeviceActionStatus
            if receipt.status != DeviceActionStatus.SUCCEEDED:
                return {
                    "status": "backoff",
                    "reason": f"读取主题 [{topic_id}] 失败: {receipt.failure_reason}",
                    "cursor_post_number": cursor_post_number,
                    "events": [],
                    "decisions": [],
                    "verification_resolved": False
                }
            topics_to_scan.append(receipt.data)
        else:
            from devices.contracts import DeviceActionRequest, DeviceActionStatus
            receipt = self.device.execute_action(DeviceActionRequest(
                action_id=f"act_browse_topics_{int(now*1000)}",
                action_type="forum.list_topics",
                target="all"
            ))
            if receipt.status != DeviceActionStatus.SUCCEEDED:
                return {
                    "status": "backoff",
                    "reason": f"获取主题列表失败: {receipt.failure_reason}",
                    "cursor_post_number": cursor_post_number,
                    "events": [],
                    "decisions": [],
                    "verification_resolved": False
                }
            t_list = receipt.data.get("topics", [])
            for t_item in t_list:
                t_receipt = self.device.execute_action(DeviceActionRequest(
                    action_id=f"act_browse_posts_{int(now*1000)}_{t_item['topic_id']}",
                    action_type="forum.list_posts",
                    target=t_item["topic_id"]
                ))
                if t_receipt.status == DeviceActionStatus.SUCCEEDED:
                    topics_to_scan.append(t_receipt.data)

        from models.schemas import EventRecord
        recorded_events = []
        decisions = []
        new_cursor = cursor_post_number
        verification_resolved = False

        for tdata in topics_to_scan:
            tid = tdata.get("topic_id", "unknown")
            posts = tdata.get("posts", [])
            new_posts = [p for p in posts if p.get("post_number", 0) > cursor_post_number]

            if not new_posts:
                continue

            for post in new_posts:
                p_num = post.get("post_number", 0)
                if p_num > new_cursor:
                    new_cursor = p_num

                raw_content = post.get("content", "")
                sanitized_content = sanitize_external_forum_content(raw_content)

                evt = EventRecord(
                    event_id=f"evt_forum_{tid}_{post.get('post_id', p_num)}",
                    owner_id="psyche",
                    session_id=f"forum_{tid}",
                    source_platform="forum",
                    source_account=post.get("author", "anonymous"),
                    source_message_id=str(post.get("post_id", p_num)),
                    target_object_id=tid,
                    timestamp=post.get("created_at", now),
                    raw_content=sanitized_content,
                    raw_reference_id=str(post.get("reply_to_post_id") or post.get("reply_to_post_number") or ""),
                    version=1,
                    metadata={
                        "topic_title": tdata.get("title", ""),
                        "category": tdata.get("category", "sandbox"),
                        "post_number": p_num,
                        "reply_to_post_number": post.get("reply_to_post_number"),
                        "reply_to_post_id": post.get("reply_to_post_id")
                    }
                )
                if db:
                    db.save_event(evt)
                recorded_events.append(evt)

                dec = self.evaluate_post(post, tdata)
                decisions.append({
                    "topic_id": tid,
                    "post_id": post.get("post_id"),
                    "post_number": p_num,
                    "decision": dec
                })

                # 核实待查线索：若正在核实 Charlie 的线索或问题，检查是否包含确凿证据
                target_q = pending_question or (pending_intent.topic_or_draft if pending_intent else None)
                if target_q:
                    has_evidence_keywords = any(ew in sanitized_content for ew in ["证实", "实验已完成", "确凿数据", "反弹已被排除", "阈值测定为"])
                    if has_evidence_keywords:
                        verification_resolved = True
                        if pending_intent:
                            pending_intent.status = IntentStatus.DONE
                            pending_intent.topic_or_draft = (pending_intent.topic_or_draft or "") + f" [查证已完成: {sanitized_content[:30]}]"
                            pending_intent.updated_at = now
                            if db:
                                db.save_pending_intent(pending_intent)
                        # 查到足够材料则提前结束本次浏览
                        break

            if verification_resolved:
                break

        if not recorded_events:
            return {
                "status": "cooldown",
                "reason": "重复无新内容，进入巡检冷却",
                "cursor_post_number": cursor_post_number,
                "events": [],
                "decisions": [],
                "verification_resolved": False
            }

        return {
            "status": "completed",
            "cursor_post_number": new_cursor,
            "events": recorded_events,
            "decisions": decisions,
            "verification_resolved": verification_resolved
        }
