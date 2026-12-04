import asyncio

from services import mood_judge

CTX = [
    "老大 → 大家：把这个卡片的音频复读一下",
    "你 → 大家：这个音频我没弄明白，文件打不开",
    "老大 → 大家：分这么低。唉，太笨了",
    "请给我很多很多token → 你：幽默5分 建议改行当计算器",
    "晓霜 → 请给我很多很多token：别呀，计算器可不会喵喵叫",
    "请给我很多很多token → 你：那我是鲸鱼 也不会帮你算分",
    "林穗岁 → 请给我很多很多token：咋活了",
    "请给我很多很多token → 你：对啊 鲸鱼不干这活",
]
TEXT = (
    "鱼宝， 做下这个题https://deepsleep.chat/prototypes/ai-human-test/self-test.html "
    "还有这个题https://deepsleep.chat/prototypes/ai-human-test/index.html 看看多少分"
)


async def main():
    print(await mood_judge.summarize(TEXT, "test_summary_topic", CTX, speaker="阿明"))


asyncio.run(main())
