from io import BytesIO
import binascii
import re
import base64
import imagehash
import httpx
from nonebot.adapters import Bot, Event
from nonebot.typing import T_State
from nonebot_plugin_alconna import At as alcAt
from nonebot_plugin_alconna import Text as alcText
from nonebot_plugin_alconna import UniMsg
from nonebot_plugin_session import EventSession
from PIL import Image
from zhenxun.services.log import logger
from zhenxun.utils.http_utils import AsyncHttpx

from ._data_source import get_img_and_at_list
from ._model import WordBank


async def check(
    bot: Bot,
    event: Event,
    message: UniMsg,
    session: EventSession,
    state: T_State,
) -> bool:
    text = message.extract_plain_text().strip()
    img_list, at_list = get_img_and_at_list(message)
    problem = text
    if not text and len(img_list) == 1:
        try:
            url = img_list[0]
            img_bytes = None
            
            # 1. 提取并清洗 Base64 数据
            if "base64://" in url:
                # 应对某些上游强行拼接 https:// 的情况
                url = url.replace("https://", "").replace("http://", "")
                b64_data = url.split("base64://", 1)[1]
                
                # 保留图片原始数据开头的 / (如 /9j/)，绝不能 lstrip('/')
                # 过滤掉换行符和制表符
                b64_data = b64_data.replace('\n', '').replace('\r', '').replace('\t', '')
                # 【核心修复】在 URL 传输中，+ 极易被转义成空格，必须替换回来
                b64_data = b64_data.replace(' ', '+')
                # 替换 URL 安全字符
                b64_data = b64_data.replace('-', '+').replace('_', '/')
                
                # 使用正则只保留合法的 Base64 字符集 A-Za-z0-9+/=
                b64_data = re.sub(r'[^A-Za-z0-9+/=]', '', b64_data)
                
                # 补齐 Padding
                missing_padding = len(b64_data) % 4
                if missing_padding == 1:
                    # 如果余数为 1，说明数据出现损坏（丢了一个字符），强行截断最后一位尝试挽救
                    b64_data = b64_data[:-1]
                    missing_padding = len(b64_data) % 4
                
                if missing_padding:
                    b64_data += '=' * (4 - missing_padding)
                    
                img_bytes = base64.b64decode(b64_data)
                
            # 2. 如果是正常的 HTTP 链接则去下载
            elif url.startswith(("http://", "https://")):
                r = await AsyncHttpx.get(url)
                img_bytes = r.content
            
            # 3. 尝试打开图片并计算哈希
            if img_bytes:
                try:
                    img = Image.open(BytesIO(img_bytes))
                    if img.mode in ("RGBA", "P", "LA"):
                        img = img.convert("RGB")
                    problem = str(imagehash.average_hash(img))
                except Exception as img_err:
                    # 即使解码出来的字节流不是图片，也只记录 debug，不抛异常
                    logger.debug(f"图片解析失败，忽略该图: {img_err}", "词条检测", session=session)
                    

                    
        except (binascii.Error, OSError, ValueError, httpx.HTTPError) as e:
            logger.warning("获取图片失败", "词条检测", session=session, e=e)
    if at_list:
        temp = ""
        # TODO: 支持更多消息类型
        for msg in message:
            if isinstance(msg, alcAt):
                temp += f"[at:{msg.target}]"
            elif isinstance(msg, alcText):
                temp += msg.text
        problem = temp
    if event.is_tome() and bot.config.nickname:
        if isinstance(message[0], alcAt) and message[0].target == bot.self_id:
            problem = f"[at:{bot.self_id}]{problem}"
        elif problem and bot.config.nickname:
            nickname = [nk for nk in bot.config.nickname if str(message).startswith(nk)]
            problem = nickname[0] + problem if nickname else problem
    if not problem:
        return False
    match_entry = await WordBank.match_entry(session.id3 or session.id2, problem)
    if match_entry is not None:
        state["problem"] = problem  # type: ignore
        state["word_bank_match"] = match_entry  # type: ignore
        return True
    return False