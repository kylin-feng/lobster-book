"""提示词拼装：用户灵魂必须对内置类型生效。"""

from lobster.defaults import DEFAULT_SOUL, GENRE_PROFILES
from lobster.prompts import (
    build_skill_lines,
    compose_system_prompt,
    ending_constraint,
    is_fiction_genre,
    resolve_profile,
)


def test_user_soul_merged_into_builtin_profile():
    profile = resolve_profile("商业/管理", "我的自定义灵魂")
    assert GENRE_PROFILES["商业/管理"]["soul"] in profile["soul"]
    assert "我的自定义灵魂" in profile["soul"]
    assert "适用于每一本书" in profile["soul"]


def test_user_soul_used_for_unknown_genre():
    profile = resolve_profile("未知类型", "自定义")
    assert profile["soul"] == "自定义"
    assert profile["use_skills"] is True


def test_unknown_genre_falls_back_to_default_soul():
    assert resolve_profile("未知类型", "")["soul"] == DEFAULT_SOUL


def test_no_duplicate_when_soul_equals_builtin():
    builtin = GENRE_PROFILES["个人成长"]["soul"]
    assert resolve_profile("个人成长", builtin)["soul"] == builtin


def test_skill_lines_only_enabled():
    skills = [
        {"name": "A", "prompt": "a", "enabled": True},
        {"name": "B", "prompt": "b", "enabled": False},
        {"name": "C", "prompt": "", "enabled": True},
    ]
    assert build_skill_lines(skills) == "- A：a"


def test_compose_includes_style_skills_and_world_for_fiction():
    prompt = compose_system_prompt(
        "小说/故事", "轻松易读", "一个故事",
        skills=[{"name": "悬念", "prompt": "留钩子", "enabled": True}],
        world={"characters": "阿甲", "locations": "海边", "plot": "", "rules": "", "misc": ""},
        user_soul="用户灵魂",
    )
    assert "小说家" in prompt
    assert "用户灵魂" in prompt
    assert "留钩子" in prompt
    assert "一个故事" in prompt
    assert "阿甲" in prompt
    assert "海边" in prompt


def test_compose_excludes_world_for_nonfiction():
    prompt = compose_system_prompt(
        "科技/AI", "专业严谨", world={"characters": "不应出现"},
        user_soul="灵魂",
    )
    assert "不应出现" not in prompt


def test_is_fiction_genre():
    assert is_fiction_genre("小说/故事") is True
    assert is_fiction_genre("科技/AI") is False


def test_ending_constraint_wording():
    fiction = ending_constraint(True)
    nonfiction = ending_constraint(False)
    assert "结局" in fiction and "完整收尾" in fiction
    assert "总结/收尾" in nonfiction
    assert "结局" not in nonfiction