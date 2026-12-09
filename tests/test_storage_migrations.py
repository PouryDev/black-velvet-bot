from __future__ import annotations

import json

import pytest
from telegram import User

from app import onboarding
from app.community import Community
from app.community_store import CommunityStore
from app.config import Settings
from app.db import Database


@pytest.mark.asyncio
async def test_adding_community_tables_keeps_existing_profiles_and_public_queue(tmp_path):
    path = str(tmp_path / "bot.db")
    original = Database(path)
    await original.init()
    await original.upsert_user(user_id=101, username="member_101", first_name="Member",
                               gender="male", positions=["top", "vers"])
    await original.enqueue(user_id=101, wanted_gender="female", wanted_positions=["bottom"])
    await original.close()
    migrated = Database(path)
    await migrated.init()
    store = CommunityStore(migrated)
    try:
        await store.init()
        await store.init()  # repeatable on every container start
        assert (await migrated.get_user(101)).positions == ("top", "vers")
        assert await migrated.is_in_queue(101)
        assert (await store.one("PRAGMA integrity_check"))[0] == "ok"
    finally:
        await migrated.close()


@pytest.mark.asyncio
async def test_inbox_lane_migration_preserves_pending_work(tmp_path):
    db = Database(str(tmp_path / "bot.db"))
    await db.init()
    await db.raw.execute("""CREATE TABLE inbox(update_id INTEGER PRIMARY KEY,payload TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
        next_attempt REAL NOT NULL DEFAULT 0,created_at REAL NOT NULL)""")
    await db.raw.execute("INSERT INTO inbox(update_id,payload,created_at) VALUES(1,'{}',0)")
    await db.raw.commit()
    try:
        store = CommunityStore(db)
        await store.init()
        row = await store.one("SELECT * FROM inbox WHERE update_id=1")
        assert row["lane"] == "unknown"
        assert row["status"] == "pending"
    finally:
        await db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("old_step", range(10))
async def test_legacy_forms_resume_missing_fields_and_invalidate_old_buttons(tmp_path, old_step):
    db = Database(str(tmp_path / "bot.db"))
    await db.init()
    legacy = dict(name="Member", age=24, gender="male", orientation="straight", position="top",
                  interest="Existing interest", limits="Existing limits", status="single", photo="existing-photo")
    data = {field: value for index, (field, value) in enumerate(legacy.items()) if index < old_step}
    data["username"] = "member_one"
    await db.raw.execute("""CREATE TABLE forms(user_id INTEGER PRIMARY KEY,nonce TEXT NOT NULL,
        purpose TEXT NOT NULL,step INTEGER NOT NULL,data TEXT NOT NULL,updated_at REAL NOT NULL)""")
    await db.raw.execute("INSERT INTO forms VALUES(1,'oldnonce','admission',?,?,123)", (old_step, json.dumps(data)))
    await db.raw.commit()
    c = Community(Settings(bot_token="123:test-token", db_path=str(tmp_path / "bot.db")), db)
    try:
        await c.store.init()
        form = await c.store.one("SELECT * FROM forms WHERE user_id=1")
        assert form["step"] == min(old_step, onboarding.FIELDS.index("vanilla_position"))
        assert form["nonce"] != "oldnonce"
        assert form["version"] == onboarding.FORM_VERSION
        assert form["purpose"] == "admission" and form["updated_at"] == 123
        assert json.loads(form["data"]) == data
        await c.store.init()
        assert dict(await c.store.one("SELECT * FROM forms WHERE user_id=1")) == dict(form)
        if old_step == len(legacy):
            who = User(1, "Member", False, username="member_one")
            for field, value in (("vanilla_position", "vers"), ("bdsm_position", "none"), ("activity_level", "role")):
                c.event = f"migration:{field}"
                form = await c.store.one("SELECT * FROM forms WHERE user_id=1")
                assert onboarding.FIELDS[form["step"]] == field
                await c.advance_form(who, form, value)
            form = await c.store.one("SELECT * FROM forms WHERE user_id=1")
            assert form["step"] == len(onboarding.FIELDS)
            saved = json.loads(form["data"])
            assert all(saved[field] == value for field, value in legacy.items())
            preview = await c.store.one("SELECT payload FROM outbox WHERE method='send_photo'")
            assert json.loads(preview["payload"])["photo"] == "existing-photo"
            assert json.loads(preview["payload"])["show_caption_above_media"] is True
        assert (await c.store.one("PRAGMA integrity_check"))[0] == "ok"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_legacy_couple_status_requires_partner_instead_of_guessing(tmp_path):
    db = Database(str(tmp_path / "bot.db"))
    await db.init()
    store = CommunityStore(db)
    try:
        await store.init()
        data = dict(name="Member", age=24, gender="male", orientation="straight", position="top",
                    interest="Existing interest", limits="Existing limits", status="couple", photo="existing-photo")
        await store.execute("INSERT INTO forms VALUES(1,'oldnonce','admission',9,?,123,1)", (json.dumps(data),))
        await store.init()
        form = await store.one("SELECT * FROM forms WHERE user_id=1")
        saved = json.loads(form["data"])
        assert "status" not in saved
        assert saved == {field: value for field, value in data.items() if field != "status"}
    finally:
        await db.close()
