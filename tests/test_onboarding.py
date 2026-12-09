from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram import User

from app import onboarding
from app.community import Community
from app.config import Settings
from app.db import Database


def profile(username="member_one", gender="male", position="top"):
    return dict(name="Member", age=24, gender=gender, orientation="bisexual", position=position,
                vanilla_position="vers", bdsm_position="switch", activity_level="dirty_talk",
                interest="A one-line answer", limits="Another one-line answer", status="single",
                photo="telegram-photo-file-id", username=username, first_name="Member")


def user(user_id=1, username="member_one"):
    return User(user_id, "Member", False, username=username)


@pytest.fixture
async def env(tmp_path):
    db = Database(str(tmp_path / "bot.db"))
    await db.init()
    c = Community(Settings(bot_token="123:test-token", db_path=str(tmp_path / "bot.db"), owner_user_id=900), db)
    await c.store.init()
    bot = SimpleNamespace(username="TestBot", get_chat_member=AsyncMock(return_value=SimpleNamespace(status="left")),
                          get_chat=AsyncMock(return_value=SimpleNamespace(username="member_one")))
    c.event = "test"
    yield c, bot
    await db.close()


async def fill_form(c, bot, who=None, activity_level="dirty_talk"):
    who = who or user()
    await c.begin_form(who, bot)
    data = profile(who.username)
    data["activity_level"] = activity_level
    for index, field in enumerate(onboarding.FIELDS):
        c.event = f"field:{index}"
        form = await c.store.one("SELECT * FROM forms WHERE user_id=?", (who.id,))
        if field in onboarding.CHOICES:
            await c.private_callback(SimpleNamespace(
                from_user=who, data=f"form:{form['nonce']}:{form['step']}:{data[field]}"), bot)
        else:
            await c.advance_form(who, form, str(data[field]) if field != "photo" else None,
                                 data[field] if field == "photo" else None)
    return await c.store.one("SELECT * FROM forms WHERE user_id=?", (who.id,))


def query(c, action="accept", request_id=1, chat_id=None):
    return SimpleNamespace(data=f"admission:{request_id}:{action}", from_user=user(900, "admin_one"),
                           message=SimpleNamespace(chat=SimpleNamespace(id=chat_id or c.settings.admin_group_id), message_id=77),
                           answer=AsyncMock())


async def payloads(c):
    return [json.loads(r["payload"]) for r in await c.store.all("SELECT payload FROM outbox ORDER BY id")]


@pytest.mark.parametrize("field,value", [("age", "17"), ("age", "101"), ("age", "adult"),
                                          ("interest", "two\nlines"), ("limits", "two\rwords"),
                                          ("limits", "a\u2028b"), ("name", "x" * 49),
                                          ("vanilla_position", "switch"), ("bdsm_position", "invalid"),
                                          ("activity_level", "invalid"), ("status", "couple"),
                                          ("status", "handle"), ("status", "@bad"),
                                          ("status", "@partner name"), ("status", "partner_one")])
def test_invalid_fields(field, value):
    with pytest.raises(ValueError):
        onboarding.validate_value(field, value)


def test_card_and_choices_are_bounded():
    data = profile()
    data.update(name="x" * 48, age=100, gender="female", position="vers_bottom", vanilla_position="bottom",
                bdsm_position="mistress", activity_level="sticker_play", interest="x" * 160, limits="x" * 160,
                status="@" + "x" * 32, username="x" * 32)
    assert onboarding.units(onboarding.card(data) + "\n\n✅ قبول شد توسط " + "😀" * 64) <= 1024
    assert onboarding.validate_value("age", "۲۴") == 24
    assert onboarding.validate_value("status", "@partner_one") == "@partner_one"
    for step in range(len(onboarding.FIELDS) + 1):
        keyboard = onboarding.form_keyboard("0123456789", step)
        if keyboard:
            assert all(len(b.callback_data.encode()) <= 64 for row in keyboard.inline_keyboard for b in row)
    assert [b.text for b in onboarding.decision_keyboard(1).inline_keyboard[0]] == ["قبول", "رد"]


def test_new_member_card_layout():
    assert onboarding.card(profile()) == (
        "✧･ﾟ: ✧･ﾟ: 𝗠𝗲𝗺𝗯𝗲𝗿 :･ﾟ✧:･ﾟ✧\n\n"
        "┌──── ⋆⋅☆⋅⋆ ────┐\n\n"
        "✦ 𝗡𝗮𝗺𝗲 : Member\n"
        "✦ 𝗔𝗴𝗲 : 24\n"
        "✦ 𝗚𝗲𝗻𝗱𝗲𝗿: Male\n"
        "✦ 𝗢𝗿𝗶𝗲𝗻𝘁𝗮𝘁𝗶𝗼𝗻: Bisexual\n"
        "✧ 𝗧𝘆𝗽𝗲 : Top\n"
        "✧ 𝗩𝗮𝗻𝗶𝗹𝗹𝗮 𝗣𝗼𝘀𝗶𝘁𝗶𝗼𝗻 : Vers\n"
        "✧ 𝗕𝗗𝗦𝗠 𝗣𝗼𝘀𝗶𝘁𝗶𝗼𝗻 : Switch\n"
        "✧ 𝗔𝗰𝘁𝗶𝘃𝗶𝘁𝘆 𝗟𝗲𝘃𝗲𝗹 : Dirty Talk\n"
        "✦ 𝗜𝗻𝘁𝗲𝗿𝗲𝘀𝘁 : A one-line answer\n"
        "✦ 𝗟𝗶𝗺𝗶𝘁𝘀 : Another one-line answer\n"
        "✦ 𝗦𝘁𝗮𝘁𝘂𝘀 : Single\n\n"
        "└──── ⋆⋅☆⋅⋆ ────┘\n\n"
        "USERNAME: @member_one\n\n"
        " 𝐒𝐮𝐩 𝐁𝐲 : 𝐋𝐮𝐬𝐭 𝐂𝐢𝐭𝐲 ♡"
    )


@pytest.mark.parametrize("field,labels", [
    ("orientation", ["Straight", "Gay", "Bisexual", "Lesbian"]),
    ("vanilla_position", ["Top", "Vers", "Bottom"]),
    ("bdsm_position", ["Slave", "Mistress", "Master", "Dom", "Sub", "Switch", "ندارم"]),
    ("activity_level", ["Sticker Play", "Role", "Dirty Talk"]),
    ("status", ["Single", "آیدی پارتنر"]),
])
def test_choice_buttons(field, labels):
    keyboard = onboarding.form_keyboard("0123456789", onboarding.FIELDS.index(field))
    assert [button.text for row in keyboard.inline_keyboard for button in row] == labels


@pytest.mark.asyncio
async def test_no_username_cannot_enter_or_submit_funnel(env):
    c, bot = env
    await c.begin_form(user(username=None), bot)
    assert await c.store.one("SELECT 1 FROM forms") is None
    form = await fill_form(c, bot)
    await c.submit_form(user(username=None), form, bot)
    assert await c.store.one("SELECT 1 FROM applications") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("activity_level", ["sticker_play", "role", "dirty_talk"])
async def test_admission_card_and_exactly_one_accept_invite(env, activity_level):
    c, bot = env
    form = await fill_form(c, bot, activity_level=activity_level)
    assert form["step"] == len(onboarding.FIELDS)
    preview = next(p for p in await payloads(c) if "photo" in p)
    assert preview["show_caption_above_media"] is True
    await c.submit_form(user(), form, bot)
    requests = await c.store.all("SELECT * FROM applications")
    assert len(requests) == 1
    card_payload = next(p for p in await payloads(c) if p["chat_id"] == c.settings.admin_group_id)
    assert "USERNAME: @member_one" in card_payload["caption"]
    assert card_payload["show_caption_above_media"] is True
    assert card_payload["photo"] == profile()["photo"]
    assert card_payload["caption"] == preview["caption"]
    bot.get_chat_member.return_value = SimpleNamespace(status="administrator")
    q = query(c)
    await c.decide(q, bot)
    await c.decide(q, bot)
    assert (await c.store.one("SELECT status FROM applications"))["status"] == "accepted"
    saved = await c.store.profile(1)
    assert saved["activity_level"] == activity_level
    assert saved["vanilla_position"] == "vers" and saved["bdsm_position"] == "switch"
    invites = await c.store.all("SELECT * FROM outbox WHERE method='admission_invite'")
    assert len(invites) == 1
    assert json.loads(invites[0]["payload"])["application_id"] == 1


@pytest.mark.asyncio
async def test_partner_button_requires_valid_username_at_new_status_step(env):
    c, bot = env
    await c.begin_form(user(), bot)
    status_step = onboarding.FIELDS.index("status")
    data = profile()
    del data["status"]
    del data["photo"]
    await c.store.execute("UPDATE forms SET step=?,data=? WHERE user_id=1", (status_step, json.dumps(data)))
    form = await c.store.one("SELECT * FROM forms WHERE user_id=1")
    c.event = "partner-button"
    await c.private_callback(SimpleNamespace(
        from_user=user(), data=f"form:{form['nonce']}:{status_step}:handle"), bot)
    assert "آیدی پارتنر" in (await payloads(c))[-1]["text"]
    assert (await c.store.one("SELECT step FROM forms WHERE user_id=1"))["step"] == status_step
    c.event = "invalid-partner"
    await c.advance_form(user(), form, "couple")
    assert (await c.store.one("SELECT step FROM forms WHERE user_id=1"))["step"] == status_step
    c.event = "valid-partner"
    await c.advance_form(user(), form, "@Partner_one")
    form = await c.store.one("SELECT * FROM forms WHERE user_id=1")
    assert form["step"] == onboarding.FIELDS.index("photo")
    assert json.loads(form["data"])["status"] == "@Partner_one"
    assert "✦ 𝗦𝘁𝗮𝘁𝘂𝘀 : @Partner_one" in onboarding.card({**profile(), **json.loads(form["data"])})


@pytest.mark.asyncio
async def test_reject_is_silent_and_nonadmins_cannot_decide(env):
    c, bot = env
    await c.store.execute("INSERT INTO applications(user_id,data,created_at) VALUES(?,?,0)", (1, json.dumps(profile())))
    unauthorized = query(c, "reject")
    unauthorized.from_user = user(901)
    await c.decide(unauthorized, bot)
    assert (await c.store.one("SELECT status FROM applications"))["status"] == "pending"
    bot.get_chat_member.return_value = SimpleNamespace(status="administrator")
    await c.decide(query(c, "reject", chat_id=-999), bot)
    assert (await c.store.one("SELECT status FROM applications"))["status"] == "pending"
    await c.decide(query(c, "reject"), bot)
    assert (await c.store.one("SELECT status FROM applications"))["status"] == "rejected"
    assert not [p for p in await payloads(c) if p["chat_id"] == 1]


@pytest.mark.asyncio
async def test_username_removed_before_accept_blocks_decision(env):
    c, bot = env
    await c.store.execute("INSERT INTO applications(user_id,data,created_at) VALUES(?,?,0)", (1, json.dumps(profile())))
    bot.get_chat_member.return_value = SimpleNamespace(status="administrator")
    bot.get_chat.return_value = SimpleNamespace(username=None)
    await c.decide(query(c), bot)
    assert (await c.store.one("SELECT status FROM applications"))["status"] == "pending"
    assert not [p for p in await payloads(c) if p["chat_id"] == 1]


@pytest.mark.asyncio
async def test_existing_member_completes_profile_without_admission(env):
    c, bot = env
    bot.get_chat_member.return_value = SimpleNamespace(status="member")
    form = await fill_form(c, bot)
    await c.submit_form(user(), form, bot)
    assert await c.store.profile(1)
    assert await c.db.get_user(1)
    assert await c.store.one("SELECT 1 FROM applications") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("username", [None, "member_one"])
@pytest.mark.parametrize("status", ["left", "kicked", "restricted"])
async def test_start_welcomes_nonmember_and_shows_join_button(env, username, status):
    c, bot = env
    bot.get_chat_member.return_value = SimpleNamespace(status=status, is_member=False)

    await c.start(SimpleNamespace(effective_user=user(username=username)), bot)

    response = (await payloads(c))[0]
    assert "خوش آمدی" in response["text"] and "Black Velvet" in response["text"]
    button = response["reply_markup"]["inline_keyboard"][0][0]
    assert button["text"] == "درخواست عضویت"
    assert button["callback_data"] == "join:begin"
    assert await c.store.one("SELECT 1 FROM forms") is None
    assert await c.store.one("SELECT 1 FROM applications") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("username", [None, "member_one"])
@pytest.mark.parametrize("status", ["member", "administrator", "creator", "restricted"])
async def test_start_welcomes_member_and_explains_private_turns(env, username, status):
    c, bot = env
    bot.get_chat_member.return_value = SimpleNamespace(status=status, is_member=True)

    await c.start(SimpleNamespace(effective_user=user(username=username)), bot)

    response = (await payloads(c))[0]
    assert "خوش آمدی" in response["text"] and "Black Velvet" in response["text"]
    assert "راهنمای رول ناشناس" in response["text"]
    assert all(command in response["text"] for command in ("/register", "/fuck", "/cancel", "/end"))
    assert "نوبت توست" in response["text"] and "پیوی" in response["text"] and "ریپلای" in response["text"]
    assert "reply_markup" not in response
    assert (await c.store.one("SELECT user_id FROM members"))["user_id"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["pending", "accepted"])
async def test_start_still_welcomes_applicant_and_does_not_duplicate_request(env, status):
    c, bot = env
    await c.store.execute("INSERT INTO applications(user_id,data,status,created_at) VALUES(?,?,?,0)",
                          (1, json.dumps(profile()), status))

    await c.start(SimpleNamespace(effective_user=user()), bot)
    c.event = "click-existing-request"
    await c.private_callback(SimpleNamespace(data="join:begin", from_user=user()), bot)

    response = (await payloads(c))[0]
    assert "خوش آمدی" in response["text"]
    if status == "pending":
        assert response["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "join:begin"
        assert "انتظار" in response["text"]
    else:
        assert "قبول شده" in response["text"]
        assert await c.store.one("SELECT 1 FROM outbox WHERE method='admission_invite'")
    assert len(await c.store.all("SELECT id FROM applications")) == 1
    assert await c.store.one("SELECT 1 FROM forms") is None


@pytest.mark.asyncio
async def test_join_button_checks_username_before_starting_form(env):
    c, bot = env
    visitor = user(username=None)
    await c.start(SimpleNamespace(effective_user=visitor), bot)
    c.event = "click-without-username"
    await c.private_callback(SimpleNamespace(data="join:begin", from_user=visitor), bot)
    assert (await payloads(c))[-1]["text"] == onboarding.NEED_USERNAME
    assert await c.store.one("SELECT 1 FROM forms") is None

    c.event = "click-after-setting-username"
    await c.private_callback(SimpleNamespace(data="join:begin", from_user=user()), bot)
    assert (await c.store.one("SELECT step FROM forms WHERE user_id=1"))["step"] == 0


@pytest.mark.asyncio
async def test_start_welcomes_even_when_telegram_cannot_check_membership(env):
    from telegram.error import Forbidden

    c, bot = env
    bot.get_chat_member.side_effect = Forbidden("membership access unavailable")

    await c.start(SimpleNamespace(effective_user=user(username=None)), bot)

    response = (await payloads(c))[0]
    assert "خوش آمدی" in response["text"]
    assert "امکان بررسی عضویت" in response["text"]
    assert "reply_markup" not in response
    assert await c.store.one("SELECT 1 FROM members") is None
    assert await c.store.one("SELECT 1 FROM forms") is None
