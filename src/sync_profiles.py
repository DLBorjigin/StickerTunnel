"""Account combinations. The original account uses its existing paths and Agent alias."""
from contextlib import contextmanager
from contextvars import ContextVar
import re
import uuid

from tunnel_core import load, save, require, sha

MAIN = "main"
ADD = "＋ 添加账号组合"
_active = ContextVar("sticker_profile", default=MAIN)


def directory(root, key):
    if key == MAIN:
        return root
    require(isinstance(key, str) and re.fullmatch("[a-f0-9]{32}", key), "账号组合标识无效。")
    return root / "profiles" / key


def choices(home):
    rows = {MAIN: "主账号"}
    for file in sorted((home / "profiles").glob("*/profile.json")):
        key = file.parent.name
        if re.fullmatch("[a-f0-9]{32}", key):
            rows[key] = load(file)["name"]
    return rows


def create(home, name):
    name = name.strip()
    require(0 < len(name) <= 16 and name.isprintable(), "请输入 1 到 16 个可见字符。")
    require(name != ADD and name not in choices(home).values(), "请换一个未使用的组合名称。")
    key = uuid.uuid4().hex
    save(directory(home, key) / "profile.json", {"name": name})
    return key


@contextmanager
def scope(key):
    require(key == MAIN or re.fullmatch("[a-f0-9]{32}", key), "账号组合标识无效。")
    token = _active.set(key)
    try:
        yield
    finally:
        _active.reset(token)


def slot():
    key = _active.get()
    return None if key == MAIN else "st-" + key


def bind(home, key, local, account, user):
    """Called under the global task lock, after both clients verify the selected accounts."""
    pair = sha((account + "|" + user).encode())
    identity = sha(user.encode())
    require(not local.get("qq") or local["qq"] == account, "QQ 与当前组合不符，请切换账号组合。")
    require(not local.get("wx_identity") or local["wx_identity"] == identity,
            "扫码账号与当前组合的微信不同，请切换账号组合。")
    require(not local.get("pair") or local["pair"] == pair, "账号与已保存的组合不符，未同步。")
    if not local.get("pair"):
        for other, name in choices(home).items():
            if key == other:
                continue
            existing = load(directory(home, other) / "local.json", {})
            require(existing.get("pair") != pair, f"这两个账号已绑定到「{name}」，请切换组合。")
        local.update(qq=account, wx_identity=identity, pair=pair)
        save(directory(home, key) / "local.json", local)
    return pair
