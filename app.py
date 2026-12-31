import asyncio
import json
import logging
import os
import random
import tempfile
from pathlib import Path
from typing import Any

import discord
from dotenv import load_dotenv

load_dotenv()

REVIEW_ROLE_ID = 1332523263628279869
REVIEW_CHANNEL_ID = 1332523267096969249
ECONOMY_DIR = Path("economy")
MONEY_FILE = ECONOMY_DIR / "money.json"
GIFT_FILE = ECONOMY_DIR / "gift.json"
SPEND_FILE = ECONOMY_DIR / "spend.json"
SPEND_ROLE_FILE = ECONOMY_DIR / "sr.json"

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("discord_bot")

機器人 = discord.機器人(intents=discord.Intents.all())
DATA_LOCK = asyncio.Lock()


def _atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON through a temporary file then atomically replace the target."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _read_json(path: Path, default: Any) -> Any:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        _atomic_write_json(path, default)
        return json.loads(json.dumps(default))
    try:
        with path.open("r", encoding="utf-8") as stream:
            return json.load(stream)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 檔案格式錯誤：{path}（{exc}）") from exc


def _money_data() -> dict[str, int]:
    data = _read_json(MONEY_FILE, {"total": 0})
    if not isinstance(data, dict):
        raise ValueError("money.json 根節點必須是 JSON 物件")
    clean: dict[str, int] = {}
    for key, value in data.items():
        if key == "total":
            continue
        try:
            amount = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"money.json 中用戶 {key} 的餘額不是整數")
        if amount < 0:
            raise ValueError(f"money.json 中用戶 {key} 的餘額為負數")
        clean[str(key)] = amount
    clean["total"] = sum(clean.values())
    return clean


def _save_money(data: dict[str, int]) -> None:
    data["total"] = sum(value for key, value in data.items() if key != "total")
    _atomic_write_json(MONEY_FILE, data)


def _gift_data() -> dict[str, dict[str, Any]]:
    data = _read_json(GIFT_FILE, {})
    if not isinstance(data, dict):
        raise ValueError("gift.json 根節點必須是 JSON 物件")
    for entry in data.values():
        if isinstance(entry, dict):
            entry["user"] = [str(uid) for uid in entry.get("user", [])]
            entry["count"] = int(entry.get("count", 0))
    return data


def _spend_data() -> dict[str, int]:
    data = _read_json(SPEND_FILE, {})
    if not isinstance(data, dict):
        raise ValueError("spend.json 根節點必須是 JSON 物件")
    return {str(k): int(v) for k, v in data.items()}


def _spend_roles_data() -> dict[str, dict[str, int]]:
    data = _read_json(SPEND_ROLE_FILE, {"spend": {}})
    if not isinstance(data, dict) or not isinstance(data.get("spend"), dict):
        raise ValueError("sr.json 格式錯誤，預期格式為 {\"spend\": {}}")
    data["spend"] = {str(k): int(v) for k, v in data["spend"].items()}
    return data


def _is_admin(ctx: discord.ApplicationContext) -> bool:
    return bool(ctx.author.guild_permissions.administrator)


async def _admin_only(ctx: discord.ApplicationContext) -> bool:
    if not _is_admin(ctx):
        await ctx.respond("Unauthorized Access. 需要管理員權限才能使用此指令。", ephemeral=True)
        return False
    return True


def emb(bot: discord.機器人, embed: discord.Embed) -> discord.Embed:
    if bot.user:
        embed.set_footer(text=bot.user.name, icon_url=bot.user.display_avatar.url)
    embed.color = random.randint(0x000000, 0xFFFFFF)
    return embed


async def _safe_error_response(ctx: discord.ApplicationContext, message: str) -> None:
    try:
        if getattr(ctx, "response", None) and ctx.response.is_done():
            await ctx.followup.send(message, ephemeral=True)
        else:
            await ctx.respond(message, ephemeral=True)
    except Exception:
        logger.exception("無法傳送指令錯誤訊息")


class 我的魔大陸(discord.ui.Modal):
    def __init__(自己, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        自己.add_item(discord.ui.InputText(
            label="服務態度", placeholder="1 - 5，限數字，非數字視為 [5]",
            min_length=1, max_length=1,
        ))
        自己.add_item(discord.ui.InputText(
            label="購買商品", placeholder="Discord Nitro 1 Month",
            style=discord.InputTextStyle.short, min_length=5, max_length=99,
        ))
        自己.add_item(discord.ui.InputText(
            label="評價內容", placeholder="好棒!下次還來!速度很快!老闆很帥!",
            style=discord.InputTextStyle.short, min_length=1, max_length=99,
            value="下次一定!",
        ))

    async def callback(自己, interaction: discord.Interaction) -> None:
        raw_rating = 自己.children[0].value.strip()
        try:
            rating = int(raw_rating)
            if not 1 <= rating <= 5:
                rating = 5
        except (TypeError, ValueError):
            rating = 5
        stars = "⭐" * rating

        channel = 機器人.get_channel(REVIEW_CHANNEL_ID)
        if channel is None:
            try:
                channel = await 機器人.fetch_channel(REVIEW_CHANNEL_ID)
            except discord.DiscordException:
                logger.exception("評價頻道 %s 無法使用", REVIEW_CHANNEL_ID)
                await interaction.response.send_message("評價提交失敗：評價頻道不存在或 機器人 無權限。", ephemeral=True)
                return

        embed = discord.Embed(
            title="叮咚！接收到新的用戶評價！",
            description=(
                f"**買家**\n{interaction.user.mention}\n"
                f"**服務態度**\n{stars}\n"
                f"**購買商品**\n{自己.children[1].value}\n"
                f"**評價內容**\n{自己.children[2].value}"
            ),
            color=random.randint(0, 0xFFFFFF),
        )
        try:
            await channel.send(embed=emb(機器人, embed))
            await interaction.response.send_message("評價成功!", ephemeral=True)
        except discord.DiscordException:
            logger.exception("發佈評價失敗")
            if not interaction.response.is_done():
                await interaction.response.send_message("評價發送失敗，請稍後再試。", ephemeral=True)


@機器人.event
async def on_ready() -> None:
    logger.info("已登入：%s | © LCMY Studio", 機器人.user)
    try:
        ECONOMY_DIR.mkdir(parents=True, exist_ok=True)
        async with DATA_LOCK:
            _money_data()
            _gift_data()
            _spend_data()
            _spend_roles_data()
    except Exception:
        logger.exception("初始化經濟系統資料檔案失敗")


@機器人.event
async def on_application_command_error(ctx: discord.ApplicationContext, error: Exception) -> None:
    original = getattr(error, "original", error)
    logger.error(
        "應用程式指令執行失敗：%s", getattr(ctx, "command", None),
        exc_info=(type(original), original, original.__traceback__),
    )
    if isinstance(original, discord.Forbidden):
        message = "機器人權限不足，無法完成操作。"
    elif isinstance(original, discord.NotFound):
        message = "找不到指定的 Discord 資源。"
    else:
        message = "操作失敗，錯誤已記錄，請稍後再試。"
    await _safe_error_response(ctx, message)

@機器人.command(name="comment", description="購買後提交商品評價",
                name_localizations={"zh-TW": "評價", "zh-CN": "评价"})
async def comment(ctx: discord.ApplicationContext) -> None:
    if not isinstance(ctx.author, discord.Member):
        await ctx.respond("只能在伺服器內使用。", ephemeral=True)
        return

    async with DATA_LOCK:
        config = _read_json(
            ECONOMY_DIR / "config.json",
            {"comment_roles": [REVIEW_ROLE_ID]}
        )
        allowed_roles = set(
            int(role_id)
            for role_id in config.get("comment_roles", [])
        )

    if not any(role.id in allowed_roles for role in ctx.author.roles):
        await ctx.respond(
            "你沒有留言評價的權限。",
            ephemeral=True
        )
        return
    await ctx.send_modal(我的魔大陸(title="添加評價"))


@機器人.command(name="pings", description="顯示目前連線延遲",
                name_localizations={"zh-TW": "延遲", "zh-CN": "延迟"})
async def pings(ctx: discord.ApplicationContext) -> None:
    embed = discord.Embed(title="當前延遲",
                          description=f"```---==={round(機器人.latency * 1000)} MS===---```")
    await ctx.respond(embed=emb(機器人, embed))


@機器人.command(name="set_money", description="管理員：設定貨幣",
                name_localizations={"zh-TW": "設置貨幣", "zh-CN": "设置货币"})
async def set_money(
    ctx: discord.ApplicationContext,
    用戶: discord.Option(discord.Member, "用戶"),
    货币: discord.Option(int, "貨幣數量(負數為扣款，例如 -30)"),
    折扣: discord.Option(str, "扣款折扣", required=False,
                         choices=["1折", "2折", "3折", "4折", "5折", "6折", "7折", "8折", "9折"]),
) -> None:
    if not await _admin_only(ctx):
        return
    if 用戶.bot:
        await ctx.respond("不能修改 機器人 的錢包。", ephemeral=True)
        return
    amount = 货币
    if amount < 0 and 折扣:
        amount = -round(abs(amount) * int(折扣.replace("折", "")) / 10)
    async with DATA_LOCK:
        data = _money_data()
        old_balance = data.get(str(用戶.id), 0)
        if old_balance + amount < 0:
            await ctx.respond(f"餘額不足：目前只有 {old_balance}。", ephemeral=True)
            return
        new_balance = old_balance + amount
        data[str(用戶.id)] = new_balance
        _save_money(data)
    action = f"減少 {abs(amount)} 貨幣" if amount < 0 else f"增加 {amount} 貨幣"
    if 折扣 and 货币 < 0:
        action += f"（{折扣}）"
    embed = discord.Embed(
        title="設置貨幣",
        description=(f"**操作者**\n- {ctx.author.mention}\n**操作**\n- {action}\n"
                     f"**用戶**\n- {用戶.mention}\n**當前貨幣數量**\n```貨幣 {new_balance}```"),
    )
    await ctx.respond(embed=emb(機器人, embed))


@機器人.command(name="show_total_money", description="管理員：顯示資料庫貨幣總額",
                name_localizations={"zh-TW": "顯示總量", "zh-CN": "显示总量"})
async def show_total_money(ctx: discord.ApplicationContext) -> None:
    if not await _admin_only(ctx):
        return
    async with DATA_LOCK:
        data = _money_data()
        total = data["total"]
        rows = [(uid, value) for uid, value in data.items() if uid != "total"]
    lines = [f"\n<@{uid}> 有 `貨幣 {value}` ({round(value / total * 100) if total else 0}%)"
             for uid, value in rows]
    description = (f"**你好，管理員 {ctx.author}**\n**資料庫內貨幣總量**\n"
                   f"```貨幣 {total}```" + "".join(lines))
    embed = discord.Embed(title="貨幣總量", description=description[:4096])
    await ctx.respond(embed=emb(機器人, embed))


@機器人.command(name="money", description="查詢使用者的貨幣餘額",
                name_localizations={"zh-TW": "查看錢包", "zh-CN": "查看钱包"})
async def money(ctx: discord.ApplicationContext,
                用戶: discord.Option(discord.Member, "要查看的用戶")) -> None:
    async with DATA_LOCK:
        data = _money_data()
        balance = data.get(str(用戶.id), 0)
    embed = discord.Embed(title=f"{用戶.display_name}的錢包", description=f"```貨幣 {balance}```")
    await ctx.respond(embed=emb(機器人, embed))


@機器人.command(name="msg", description="管理員：讓機器人傳送一般訊息",
                name_localizations={"zh-TW": "發送信息", "zh-CN": "发送信息"})
async def msg(ctx: discord.ApplicationContext,
              message: discord.Option(str, "信息(\\n換行)")) -> None:
    if not await _admin_only(ctx):
        return
    await ctx.channel.send(message.replace("\\n", "\n"))
    await ctx.respond("成功發送信息", ephemeral=True)


@機器人.command(name="embeds", description="管理員：讓機器人傳送嵌入訊息",
                name_localizations={"zh-TW": "嵌入信息", "zh-CN": "嵌入信息"})
async def embeds(ctx: discord.ApplicationContext,
                 title: discord.Option(str, "標題"),
                 description: discord.Option(str, "內文(\\n換行)")) -> None:
    if not await _admin_only(ctx):
        return
    embed = discord.Embed(title=title, description=description.replace("\\n", "\n"))
    await ctx.channel.send(embed=embed)
    await ctx.respond("成功發送嵌入信息", ephemeral=True)


@機器人.command(name="add_gift", description="管理員：新增禮物兌換碼",
                name_localizations={"zh-TW": "添加代碼", "zh-CN": "添加代码"})
async def add_gift(ctx: discord.ApplicationContext,
                   code: discord.Option(str, "代碼(例：abc123)"),
                   gift: discord.Option(str, "禮物(ex:Nitro x1)"),
                   quantity: discord.Option(int, "禮物數量(>=1)", min_value=1)) -> None:
    if not await _admin_only(ctx):
        return
    code = code.strip()
    if not code:
        await ctx.respond("代碼不能為空。", ephemeral=True)
        return
    async with DATA_LOCK:
        data = _gift_data()
        if code in data:
            await ctx.respond("此代碼已存在；為避免覆蓋已兌換紀錄，請使用新的代碼。", ephemeral=True)
            return
        data[code] = {"gift": gift, "count": quantity, "user": []}
        _atomic_write_json(GIFT_FILE, data)
    await ctx.respond(f"已添加新的禮物代碼：`{code}`，數量：`{quantity}`，可換取：`{gift}`")


@機器人.command(name="remove_code", description="管理員：停用禮物兌換碼",
                name_localizations={"zh-TW": "移除代碼", "zh-CN": "移除代码"})
async def remove_code(ctx: discord.ApplicationContext,
                      code: discord.Option(str, "代碼(例：abc123)")) -> None:
    if not await _admin_only(ctx):
        return
    async with DATA_LOCK:
        data = _gift_data()
        if code not in data:
            await ctx.respond("此代碼不存在", ephemeral=True)
            return
        data[code]["count"] = 0
        _atomic_write_json(GIFT_FILE, data)
    await ctx.respond(f"已移除代碼 `{code}`")


@機器人.command(name="gift_code", description="管理員：查詢禮物兌換碼",
                name_localizations={"zh-TW": "查詢代碼", "zh-CN": "查询代码"})
async def gift_code(ctx: discord.ApplicationContext,
                    code: discord.Option(str, "代碼(例：abc123)")) -> None:
    if not await _admin_only(ctx):
        return
    async with DATA_LOCK:
        data = _gift_data()
        entry = data.get(code)
        if not entry or entry["count"] <= 0:
            await ctx.respond("此代碼不存在或已無剩餘數量。", ephemeral=True)
            return
        users = entry.get("user", [])
    user_text = "".join(f"\n<@{uid}>" for uid in users) or "\n無"
    embed = discord.Embed(
        title="代碼查詢",
        description=(f"**代碼**\n- {code}\n**禮物**\n- {entry['gift']}\n"
                     f"**剩餘數量**\n- {entry['count']}\n**兌換用戶**{user_text}")[:4096],
    )
    await ctx.respond(embed=emb(機器人, embed), ephemeral=True)


@機器人.command(name="redeem", description="使用禮物兌換碼兌換獎品",
                name_localizations={"zh-TW": "兌換", "zh-CN": "兑换"})
async def redeem(ctx: discord.ApplicationContext,
                 code: discord.Option(str, "禮物代碼")) -> None:
    async with DATA_LOCK:
        data = _gift_data()
        entry = data.get(code)
        if not entry or entry.get("count", 0) <= 0:
            await ctx.respond("無效代碼", ephemeral=True)
            return
        user_id = str(ctx.author.id)
        if user_id in entry["user"]:
            await ctx.respond("你已兌換過此代碼", ephemeral=True)
            return
        entry["user"].append(user_id)
        entry["count"] -= 1
        _atomic_write_json(GIFT_FILE, data)
        gift_name = entry["gift"]
    embed = discord.Embed(
        title="兌換成功",
        description=f"**用戶**\n- {ctx.author.mention}\n**代碼**\n- {code}\n**禮物**\n- {gift_name}",
    )
    await ctx.respond(embed=emb(機器人, embed), ephemeral=True)


@機器人.command(name="pay", description="將貨幣轉帳給其他使用者",
                name_localizations={"zh-TW": "轉賬", "zh-CN": "转账"})
async def pay(ctx: discord.ApplicationContext,
              用戶: discord.Option(discord.Member, "用戶"),
              金額: discord.Option(int, "金額", min_value=1)) -> None:
    if 用戶.bot:
        await ctx.respond("你無法轉賬給 機器人", ephemeral=True)
        return
    if 用戶.id == ctx.author.id:
        await ctx.respond("不能轉賬給自己。", ephemeral=True)
        return
    async with DATA_LOCK:
        data = _money_data()
        sender_id, receiver_id = str(ctx.author.id), str(用戶.id)
        sender_balance = data.get(sender_id, 0)
        if sender_balance < 金額:
            await ctx.respond("餘額不足", ephemeral=True)
            return
        data[sender_id] = sender_balance - 金額
        data[receiver_id] = data.get(receiver_id, 0) + 金額
        _save_money(data)
    embed = discord.Embed(
        title="轉賬成功",
        description=(f"**轉賬者**\n- {ctx.author.mention}\n**轉賬至**\n- {用戶.mention}\n"
                     f"**金額**\n- 貨幣 {金額}"),
    )
    await ctx.respond(embed=emb(機器人, embed))


@機器人.command(name="log", description="管理員專用：記錄使用者消費金額",
                name_localizations={"zh-CN": "記錄消費", "zh-TW": "記錄消費"})
async def log(ctx: discord.ApplicationContext,
              user: discord.Option(discord.Member, "用戶"),
              money: discord.Option(int, "消費金額", min_value=0)) -> None:
    if not await _admin_only(ctx):
        return
    if user.bot:
        await ctx.respond("不能為 機器人 記錄消費。", ephemeral=True)
        return
    await ctx.defer()
    async with DATA_LOCK:
        spend_data = _spend_data()
        total_spend = spend_data.get(str(user.id), 0) + money
        if total_spend < 0:
            await ctx.followup.send("累計消費不能低於 0。", ephemeral=True)
            return
        spend_data[str(user.id)] = total_spend
        roles_data = _spend_roles_data()["spend"]
        _atomic_write_json(SPEND_FILE, spend_data)

    guild = ctx.guild
    if guild is None:
        await ctx.followup.send("此命令只能在伺服器內使用。", ephemeral=True)
        return
    awarded: list[str] = []
    failed: list[str] = []
    for threshold_text, role_id in sorted(roles_data.items(), key=lambda item: int(item[0])):
        if total_spend < int(threshold_text):
            continue
        role = guild.get_role(int(role_id))
        if role is None:
            failed.append(str(role_id))
            continue
        if role not in user.roles:
            try:
                await user.add_roles(role, reason=f"累計消費達到 {threshold_text}")
                awarded.append(role.mention)
            except discord.DiscordException:
                logger.exception("Failed to assign spend role %s to user %s", role_id, user.id)
                failed.append(str(role_id))
    hint = f"；已獲得身份組：{'、'.join(awarded)}" if awarded else ""
    if failed:
        hint += f"；以下身份組未能添加（檢查 機器人 權限/階級/ID）：{', '.join(failed)}"
    await ctx.followup.send(f"已記錄用戶 {user.mention} 的 {money} 新臺幣 消費；累計消費 {total_spend} 新臺幣{hint}")


@機器人.command(name="spend", description="查詢使用者累計消費金額",
                name_localizations={"zh-CN": "消費金額", "zh-TW": "消費金額"})
async def spend(ctx: discord.ApplicationContext,
                user: discord.Option(discord.Member, "用戶")) -> None:
    async with DATA_LOCK:
        data = _spend_data()
        amount = data.get(str(user.id), 0)
    embed = discord.Embed(
        title="消費金額",
        description=f"用戶 {user.mention} 累計消費了 {amount} 新臺幣!",
    )
    await ctx.respond(embed=emb(機器人, embed))


@機器人.command(name="spend_role", description="設定消費門檻對應的身分組",name_localizations={"zh-CN": "設置消費身份組", "zh-TW": "設置消費身份組"})
async def spend_role(
    ctx: discord.ApplicationContext,
    消費: discord.Option(int, "消費金額", min_value=1, max_value=2147483647),
    身份組: discord.Option(discord.Role, "要給予的身份組"),
    移除: discord.Option(str, "選擇是以移除指定金額的身份組設置",
                         choices=["是", "否"], required=False),
) -> None:
    if not await _admin_only(ctx):
        return
    if 身份組.is_default() or 身份組.managed:
        await ctx.respond("不能綁定 @everyone 或整合管理的身份組。", ephemeral=True)
        return
    async with DATA_LOCK:
        data = _spend_roles_data()
        if 移除 == "是":
            if str(消費) not in data["spend"]:
                await ctx.respond(f"錯誤！消費 {消費} 本來就沒有綁定身份組。", ephemeral=True)
                return
            data["spend"].pop(str(消費))
            _atomic_write_json(SPEND_ROLE_FILE, data)
            await ctx.respond(f"現在消費 {消費} 不會再自動給予身份組。", ephemeral=True)
            return
        data["spend"][str(消費)] = 身份組.id
        _atomic_write_json(SPEND_ROLE_FILE, data)
    await ctx.respond(
        f"成功！現在累計消費達到 {消費} 將給予 {身份組.mention}（需要使用 記錄消費指令記錄）。",
        ephemeral=True,
    )

@機器人.command(name="set_comment_role",name_localizations={"zh-CN": "設置評價身份組", "zh-TW": "設置評價身份組"}, description="管理員專用：設定可提交評價的身分組")
async def set_comment_role(ctx: discord.ApplicationContext, 身份組: discord.Option(discord.Role, "身份組"), 操作: discord.Option(str, "添加或移除", choices=["添加", "移除"])):
    if not await _admin_only(ctx): return
    if 身份組.is_default() or 身份組.managed: return await ctx.respond("無效身份組。", ephemeral=True)
    async with DATA_LOCK:
        config = _read_json(ECONOMY_DIR / "config.json", {"comment_roles": [REVIEW_ROLE_ID]})
        roles = set(map(int, config.get("comment_roles", [])))
        roles.add(身份組.id) if 操作 == "添加" else roles.discard(身份組.id)
        config["comment_roles"] = sorted(roles)
        _atomic_write_json(ECONOMY_DIR / "config.json", config)
    await ctx.respond(f"已{操作}留言身份組：{身份組.mention}", ephemeral=True)

if __name__ == "__main__":
    token = os.getenv("TOKEN")
    if not token:
        raise RuntimeError("找不到 TOKEN，請在 .env 設置 TOKEN=你的Discord 機器人 Token")
    try:
        機器人.run(token)
    except KeyboardInterrupt:
        logger.info("已停止機器人")
    except Exception:
        logger.exception("機器人意外終止，請重試。")
        raise
