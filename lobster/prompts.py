"""写作提示词拼装：把用户灵魂与内置类型画像合并。"""

from typing import Iterable, Mapping, Optional

from .defaults import DEFAULT_SOUL, GENRE_PROFILES, STYLE_MODIFIERS


def is_fiction_genre(genre: str) -> bool:
    return any(key in (genre or "") for key in ("小说", "故事"))


def resolve_profile(genre: str, user_soul: Optional[str] = None) -> dict:
    """返回类型画像；用户灵魂永远追加到内置人格之后（覆盖未知类型）。"""
    profile = GENRE_PROFILES.get(genre)
    if profile is None:
        profile = {
            "soul": (user_soul or "").strip() or DEFAULT_SOUL,
            "rules": f"写作方向：{genre or '通用'}类书籍，每节约800字，结构清晰。",
            "title_hint": "标题内容连贯，覆盖该节点应包含的主题。",
            "is_fiction": is_fiction_genre(genre),
            "use_skills": True,
        }
        return dict(profile)

    result = dict(profile)
    builtin = profile.get("soul", "").strip()
    extra = (user_soul or "").strip()
    if extra and extra != builtin:
        result["soul"] = (
            builtin
            + "\n\n【用户灵魂补充（适用于每一本书，在不违反上述规范时优先遵循）】\n"
            + extra
        )
    return result


def build_skill_lines(skills: Iterable[Mapping]) -> str:
    lines = []
    for skill in skills or []:
        if not skill.get("enabled"):
            continue
        name = str(skill.get("name") or "").strip()
        prompt = str(skill.get("prompt") or "").strip()
        if name and prompt:
            lines.append(f"- {name}：{prompt}")
    return "\n".join(lines)


def ending_constraint(is_fiction: bool) -> str:
    """章节级生成时的收尾约束；只在真正结尾的层级使用。"""
    if is_fiction:
        return ("【重要】最后1-2个标题必须是明确的结局章节，"
                "故事必须有完整收尾，不允许无结局收场。\n")
    return ("【重要】最后1个标题必须是全书总结/收尾章节，"
            "给读者明确的落点。\n")


def _world_block(key: str, label: str, world: Mapping) -> str:
    value = str(world.get(key, "") or "").strip()
    return f"\n\n【{label}】\n{value}" if value else ""


def compose_system_prompt(genre: str, style: str, brief: str = "", skills: Iterable[Mapping] = (),
                          world: Optional[Mapping] = None,
                          user_soul: Optional[str] = None) -> str:
    """拼装系统提示词。用户灵魂对六种内置类型同样生效。"""
    profile = resolve_profile(genre, user_soul)
    skill_lines = build_skill_lines(skills)
    style_mod = STYLE_MODIFIERS.get(style, "")
    parts = [
        profile["soul"],
        f"\n\n【写作规范】{profile['rules']}",
    ]
    if style_mod:
        parts.append(f"\n【风格要求】{style_mod}")
    parts.append("\n【字数】每节约800字。")
    if profile.get("use_skills", True) and skill_lines:
        parts.append(f"\n\n【用户配置技能】\n{skill_lines}")
    if brief:
        parts.append(f"\n\n【故事背景/大纲】{brief}")
    if profile.get("is_fiction") and world:
        parts.append(_world_block("characters", "人物档案，严格遵守人物设定", world))
        parts.append(_world_block("locations", "场所设定，严格遵守地点描述", world))
        parts.append(_world_block("plot", "核心情节/任务线，按此推进故事", world))
        parts.append(_world_block("rules", "世界规则与逻辑约束，不得违反", world))
        parts.append(_world_block("misc", "其他写作备注", world))
    return "".join(parts)