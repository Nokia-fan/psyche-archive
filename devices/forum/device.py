"""
devices/forum/device.py - 论坛外部设备适配器 (Forum External Device)
-----------------------------------------------------------------------------
开源素材移植说明与许可证声明 (Open Source Attribution & MIT License):
1. 参考上游:
   - dsher-bbs-plugin (https://github.com/kimirong/dsher-bbs-plugin, MIT License)
     参考实现: 论坛前后端分层、会话凭据隔离、按主题 ID 与楼层定位寻址。
   - Discourse 官方 API (https://docs.discourse.org/#tag/Posts)
     参考实现: 主题获取、楼层帖子结构、创建帖子/回复的标准字段契约。
2. 架构与安全边界:
   - 严格遵循规范第 3 节安全底线: 实际写入须对配置中明确指定的账号、目标和版块启用；
     若未显式启用写权限，阻断发布并返回安全失败回执。
   - 细分动作: forum.read (只读楼层定位), forum.draft (草稿生成预演), forum.publish (授权发帖)。
-----------------------------------------------------------------------------
"""
import time
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field

from devices.base import BaseExternalDevice
from devices.contracts import (
    DeviceCapabilities,
    DeviceActionRequest,
    DeviceActionReceipt,
    DeviceActionStatus
)


class ForumDeviceConfig(BaseModel):
    """论坛设备运行配置"""
    base_url: str = "https://discourse.example.com"
    api_key: Optional[str] = None
    api_username: str = "psyche_bot"
    is_mock: bool = True
    allow_write: bool = False  # 安全默认: 关闭写权限
    allowed_categories: List[str] = Field(default_factory=lambda: ["sandbox", "test"])  # 仅允许测试版块写


class ForumDevice(BaseExternalDevice):
    """
    可独立运行的论坛外部设备 (Discourse / Web 论坛契约)
    """
    def __init__(self, config: Optional[ForumDeviceConfig] = None):
        super().__init__(adapter_id="forum")
        self.config = config or ForumDeviceConfig()
        self._mock_topics: Dict[str, Dict[str, Any]] = {
            "topic_42": {
                "topic_id": "topic_42",
                "title": "关于现代认知智能体与精神分析心智的讨论",
                "category": "sandbox",
                "posts": [
                    {
                        "post_id": "post_42_1",
                        "post_number": 1,
                        "author": "Alice",
                        "content": "大家好，如何看待基于大他者规范与本我驱力建模的智能体架构？",
                        "created_at": 1793700000.0
                    },
                    {
                        "post_id": "post_42_2",
                        "post_number": 2,
                        "author": "Bob",
                        "content": "核心在于实在界生理熔断与符号界的平衡，期待更多实验落地。",
                        "created_at": 1793700500.0
                    }
                ]
            }
        }

    def get_capabilities(self) -> DeviceCapabilities:
        return DeviceCapabilities(
            adapter_id=self.adapter_id,
            protocol_version="1.0.0",
            supported_actions=["forum.read", "forum.list_topics", "forum.list_posts", "forum.draft", "forum.publish"],
            target_type="forum_topic",
            auth_requirements={"username": self.config.api_username, "allow_write": self.config.allow_write},
            health_status="healthy",
            metadata={"base_url": self.config.base_url, "is_mock": self.config.is_mock}
        )

    def _execute_internal(self, request: DeviceActionRequest) -> DeviceActionReceipt:
        action_type = request.action_type
        target = request.target  # topic_id 或 "new_topic" 或 category

        if action_type == "forum.list_topics":
            return self._handle_list_topics(request, target)
        elif action_type == "forum.list_posts":
            return self._handle_list_posts(request, target)
        elif action_type == "forum.read":
            return self._handle_read(request, target)
        elif action_type == "forum.draft":
            return self._handle_draft(request, target)
        elif action_type == "forum.publish":
            return self._handle_publish(request, target)

        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.UNSUPPORTED,
            failure_reason=f"论坛设备不支持动作: {action_type}"
        )

    def _handle_list_topics(self, request: DeviceActionRequest, target: str) -> DeviceActionReceipt:
        """显式列表读取主题列表"""
        topics_summary = []
        for tid, tdata in self._mock_topics.items():
            topics_summary.append({
                "topic_id": tid,
                "title": tdata.get("title", ""),
                "category": tdata.get("category", "sandbox"),
                "post_count": len(tdata.get("posts", [])),
                "is_closed": bool(tdata.get("is_closed", False)),
                "latest_post_ts": tdata.get("posts", [{}])[-1].get("created_at", 0.0) if tdata.get("posts") else 0.0
            })
        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.SUCCEEDED,
            platform_id="topic_list",
            data={"topics": topics_summary, "total": len(topics_summary)}
        )

    def _handle_list_posts(self, request: DeviceActionRequest, target: str) -> DeviceActionReceipt:
        """显式读取指定主题的所有楼层列表"""
        topic_data = self._mock_topics.get(target)
        if not topic_data:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason=f"论坛主题 [{target}] 不存在"
            )
        posts = topic_data.get("posts", [])
        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.SUCCEEDED,
            platform_id=target,
            data={
                "topic_id": target,
                "title": topic_data.get("title", ""),
                "category": topic_data.get("category", "sandbox"),
                "is_closed": bool(topic_data.get("is_closed", False)),
                "posts": posts,
                "total_posts": len(posts)
            }
        )

    def _handle_read(self, request: DeviceActionRequest, target: str) -> DeviceActionReceipt:
        """读取指定主题和楼层 (读不到指定楼层返回明确错误，不可隐式回退到首楼)"""
        # 如果未指定 post_number，且显式要求读全帖，则返回全部楼层
        if "post_number" not in request.params:
            return self._handle_list_posts(request, target)

        post_number = int(request.params["post_number"])
        topic_data = self._mock_topics.get(target)
        if not topic_data:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason=f"论坛主题 [{target}] 不存在"
            )

        posts = topic_data.get("posts", [])
        matched_post = next((p for p in posts if p["post_number"] == post_number), None)
        if not matched_post:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason=f"论坛主题 [{target}] 不存在指定楼层 #{post_number}"
            )

        event_id = f"evt_forum_{target}_{matched_post['post_id']}"
        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.SUCCEEDED,
            platform_id=matched_post["post_id"],
            data={
                "topic_id": target,
                "title": topic_data["title"],
                "category": topic_data["category"],
                "post": matched_post,
                "event_id": event_id,
                "source_version": 1
            }
        )

    def _handle_draft(self, request: DeviceActionRequest, target: str) -> DeviceActionReceipt:
        """只读生成草稿预演，不发起网络写操作"""
        raw_text = request.params.get("text", "")
        reply_to_post = request.params.get("reply_to_post_number", 1)

        draft_content = f"【论坛回复草稿】引用楼层 #{reply_to_post}:\n{raw_text}\n\n---\n*由 Psyche 认知中枢生成，等待授权发布*"
        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.SUCCEEDED,
            platform_id=f"draft_{target}_{int(time.time()*1000)}",
            data={
                "topic_id": target,
                "draft_text": draft_content,
                "is_draft": True
            }
        )

    def _handle_publish(self, request: DeviceActionRequest, target: str) -> DeviceActionReceipt:
        """执行发布操作 (严格进行写安全权限检查)"""
        if not self.config.allow_write:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason="安全网关拦截: 论坛设备未开启 allow_write 写权限，禁止外部发布写操作"
            )

        category = request.params.get("category", "sandbox")
        if category not in self.config.allowed_categories:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason=f"安全网关拦截: 目标版块 [{category}] 未在允许的测试版块列表 {self.config.allowed_categories} 中"
            )

        raw_text = request.params.get("text", "")

        # 1. 独立新主题发布
        if target == "new_topic":
            title = request.params.get("title", f"认知探索：{raw_text[:20]}")
            new_topic_id = f"topic_{int(time.time()*1000)}"
            new_post_id = f"post_{new_topic_id}_1"
            platform_url = f"{self.config.base_url}/t/{new_topic_id}"
            source_topic_ref = request.params.get("source_topic_ref")

            self._mock_topics[new_topic_id] = {
                "topic_id": new_topic_id,
                "title": title,
                "category": category,
                "is_closed": False,
                "source_topic_ref": source_topic_ref,
                "posts": [
                    {
                        "post_id": new_post_id,
                        "post_number": 1,
                        "author": self.config.api_username,
                        "content": raw_text,
                        "created_at": time.time()
                    }
                ]
            }
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.SUCCEEDED,
                platform_id=new_topic_id,
                data={
                    "topic_id": new_topic_id,
                    "post_id": new_post_id,
                    "url": platform_url,
                    "title": title,
                    "category": category,
                    "author": self.config.api_username,
                    "source_topic_ref": source_topic_ref
                }
            )

        # 2. 回复已有主题或楼层
        if target not in self._mock_topics:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason=f"目标主题不存在: {target} (topic_not_found)"
            )

        topic_data = self._mock_topics[target]

        # 检查主题是否锁定
        if topic_data.get("is_closed"):
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason="论坛主题已锁定，禁止回复 (topic_closed)"
            )

        curr_posts = topic_data.get("posts", [])
        reply_to_num = request.params.get("reply_to_post_number")
        parent_post_id = None

        if reply_to_num is not None:
            r_num = int(reply_to_num)
            parent = next((p for p in curr_posts if p["post_number"] == r_num), None)
            if not parent:
                return DeviceActionReceipt(
                    action_id=request.action_id,
                    receipt_ts=time.time(),
                    status=DeviceActionStatus.FAILED,
                    failure_reason=f"目标父楼层 #{r_num} 不存在，禁止定向悬空回复 (floor_missing)"
                )
            parent_post_id = parent["post_id"]

        # 幂等查重: 检查是否已有完全相同的回复内容已发布
        existing_dup = next(
            (p for p in curr_posts if p["author"] == self.config.api_username and p["content"] == raw_text),
            None
        )
        if existing_dup:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.SUCCEEDED,
                platform_id=existing_dup["post_id"],
                data={
                    "topic_id": target,
                    "post_id": existing_dup["post_id"],
                    "url": f"{self.config.base_url}/t/{target}/{existing_dup['post_id']}",
                    "is_duplicate_ignored": True,
                    "author": self.config.api_username
                }
            )

        new_post_id = f"post_pub_{int(time.time()*1000)}"
        platform_url = f"{self.config.base_url}/t/{target}/{new_post_id}"

        new_post = {
            "post_id": new_post_id,
            "post_number": len(curr_posts) + 1,
            "reply_to_post_number": int(reply_to_num) if reply_to_num else None,
            "reply_to_post_id": parent_post_id,
            "author": self.config.api_username,
            "content": raw_text,
            "created_at": time.time()
        }
        curr_posts.append(new_post)

        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.SUCCEEDED,
            platform_id=new_post_id,
            data={
                "topic_id": target,
                "post_id": new_post_id,
                "post_number": new_post["post_number"],
                "reply_to_post_number": new_post["reply_to_post_number"],
                "url": platform_url,
                "author": self.config.api_username
            }
        )
