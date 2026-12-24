"""
psyche/skill_loader.py - 本地 Skill 目录管理、总索引解析与沙箱安全加载器
遵循 PSYCHE_PERSONALITY_SKILLS_PLAN.md 规范:
1. 总索引解析: 启动时解析项目根目录 SKILLS.md，记录技能 ID、用途和入口相对路径。
2. 异常自愈: 技能缺失、重复或路径无效时给出可诊断日志，不阻断正常对话。
3. 沙箱安全校验: 加载时强校验目标路径，杜绝路径穿越越界攻击。
4. 长度护栏: 正文施加硬性字符上限，防止长技能导致 Token 爆炸。
5. 纯只读: 加载 Skill 仅读取说明与指导文本，绝对不执行任何未受控脚本。
"""

import os
import re
from typing import Dict, List, Optional
from pydantic import BaseModel, Field

class SkillMeta(BaseModel):
    """技能元数据"""
    skill_id: str = Field(description="技能唯一标识")
    name: str = Field(default="", description="技能可读名称")
    description: str = Field(description="技能用途说明")
    entry_path: str = Field(description="入口文件相对路径 (相对于项目根目录)")
    is_valid: bool = Field(default=True, description="入口路径与有效性校验结果")
    diagnostic_error: Optional[str] = Field(default=None, description="可诊断的加载异常信息")

class SkillContent(BaseModel):
    """加载后的技能正文"""
    skill_id: str
    name: str
    description: str
    entry_path: str
    instructions: str = Field(description="技能执行说明与步骤")
    truncated: bool = False

class SkillLoader:
    MAX_INSTRUCTION_CHARS = 2500  # 技能正文硬上限，防止提示词爆炸

    def __init__(self, workspace_root: Optional[str] = None):
        self.workspace_root = os.path.abspath(workspace_root or os.getcwd())
        self.skills_dir = os.path.abspath(os.path.join(self.workspace_root, ".agents", "skills"))
        self.index_file = os.path.abspath(os.path.join(self.workspace_root, "SKILLS.md"))
        self.registry: Dict[str, SkillMeta] = {}
        self.load_index()

    def load_index(self) -> Dict[str, SkillMeta]:
        """从根目录 SKILLS.md 解析并刷新技能总索引"""
        self.registry = {}
        if not os.path.exists(self.index_file):
            print(f"[SkillLoader] 提示: 未在根目录找到 SKILLS.md ({self.index_file})")
            return self.registry

        try:
            with open(self.index_file, "r", encoding="utf-8") as f:
                content = f.read()
        except Exception as e:
            print(f"[SkillLoader] 警告: 读取 SKILLS.md 失败: {e}")
            return self.registry

        # 解析 Markdown 表格或列表条目
        # 支持格式 1: | 技能ID | 描述/用途 | 入口相对路径 |
        # 支持格式 2: - **skill_id**: 描述 (入口: path)
        lines = content.splitlines()
        for line in lines:
            line_str = line.strip()
            if not line_str or line_str.startswith("#"):
                continue

            # 表格解析: | id | desc | path |
            if line_str.startswith("|") and not re.match(r"^\|[\s\-:|]+\|$", line_str):
                parts = [p.strip() for p in line_str.split("|")[1:-1]]
                if len(parts) >= 3 and parts[0].lower() not in ("技能id", "skill_id", "id"):
                    s_id = parts[0]
                    s_desc = parts[1]
                    s_path = parts[2]
                    self._register_entry(s_id, s_desc, s_path)

            # 列表解析: - **skill-id**: 描述 (入口: path)
            list_match = re.search(r"-\s*\*\*([a-zA-Z0-9_\-]+)\*\*\s*[:：]\s*(.*?)(?:\(入口[:：]\s*([^\)]+)\))?$", line_str)
            if list_match:
                s_id = list_match.group(1).strip()
                s_desc = list_match.group(2).strip()
                s_path = (list_match.group(3) or f".agents/skills/{s_id}/SKILL.md").strip()
                self._register_entry(s_id, s_desc, s_path)

        return self.registry

    def _register_entry(self, skill_id: str, desc: str, rel_path: str):
        """登记并校验单个技能元数据"""
        clean_id = skill_id.strip()
        clean_desc = desc.strip()
        clean_path = rel_path.strip().replace("\\", "/")

        if clean_id in self.registry:
            diag = f"重复的技能ID: {clean_id}，已忽略后续重复项"
            print(f"[SkillLoader] 诊断警告: {diag}")
            return

        meta = SkillMeta(
            skill_id=clean_id,
            name=clean_id,
            description=clean_desc,
            entry_path=clean_path,
            is_valid=True
        )

        # 路径校验
        full_path = os.path.abspath(os.path.join(self.workspace_root, clean_path))
        if not self._is_path_safe(full_path):
            meta.is_valid = False
            meta.diagnostic_error = f"非法入口路径越界: {clean_path}，必须限定在 .agents/skills 目录内"
            print(f"[SkillLoader] 诊断错误: {meta.diagnostic_error}")
        elif not os.path.exists(full_path):
            meta.is_valid = False
            meta.diagnostic_error = f"技能入口文件不存在: {clean_path}"
            print(f"[SkillLoader] 诊断警告: {meta.diagnostic_error}")

        self.registry[clean_id] = meta

    def _is_path_safe(self, target_abs_path: str) -> bool:
        """安全沙箱边界校验: 确保目标路径严格落在 .agents/skills 目录内，杜绝路径穿越"""
        try:
            target = os.path.abspath(target_abs_path)
            skills_root = os.path.abspath(self.skills_dir)
            # 严格检查 commonpath
            common = os.path.commonpath([target, skills_root])
            return common == skills_root
        except Exception:
            return False

    def get_skill(self, skill_id: str) -> Optional[SkillContent]:
        """根据技能 ID 安全加载技能正文"""
        meta = self.registry.get(skill_id)
        if not meta:
            return None

        full_path = os.path.abspath(os.path.join(self.workspace_root, meta.entry_path))

        # 路径安全二次护栏
        if not self._is_path_safe(full_path):
            print(f"[SkillLoader] 安全拒绝: 检测到越界路径请求 {full_path}")
            return None

        if not os.path.exists(full_path) or not os.path.isfile(full_path):
            print(f"[SkillLoader] 读取失败: 入口文件不存在 {full_path}")
            return None

        try:
            with open(full_path, "r", encoding="utf-8") as f:
                raw_text = f.read()

            # 长度上限截断护栏
            truncated = False
            if len(raw_text) > self.MAX_INSTRUCTION_CHARS:
                raw_text = raw_text[:self.MAX_INSTRUCTION_CHARS] + "\n\n<!-- [SkillLoader: 内容已达上限安全截断] -->"
                truncated = True

            return SkillContent(
                skill_id=meta.skill_id,
                name=meta.name or meta.skill_id,
                description=meta.description,
                entry_path=meta.entry_path,
                instructions=raw_text.strip(),
                truncated=truncated
            )
        except Exception as e:
            print(f"[SkillLoader] 读取技能正文异常: {e}")
            return None

    def match_skill_for_input(self, user_input: str) -> Optional[str]:
        """
        根据用户输入匹配最适宜的 Skill ID:
        1. 优先匹配显式点名 (包含技能 ID 或其别名/核心关键词)
        2. 若无命中则返回 None (普通对话无需加载技能)
        """
        if not user_input or not user_input.strip():
            return None

        clean_in = user_input.lower().strip()

        # 1. 显式 ID 匹配
        for s_id in self.registry:
            if s_id.lower() in clean_in:
                if self.registry[s_id].is_valid:
                    return s_id

        # 2. 关键意图语义触发规则
        # 本地服务排障
        if any(kw in clean_in for kw in ["服务排障", "服务调试", "检查服务", "排障服务", "local-service-debug", "测试服务"]):
            if "local-service-debug" in self.registry and self.registry["local-service-debug"].is_valid:
                return "local-service-debug"

        return None

    def list_available_skills_summary(self) -> List[Dict[str, str]]:
        """列出当前已注册且有效的所有技能简要清单，供模型发现"""
        return [
            {
                "skill_id": meta.skill_id,
                "description": meta.description
            }
            for meta in self.registry.values()
            if meta.is_valid
        ]
