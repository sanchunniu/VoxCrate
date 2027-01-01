"""Seed-TTS 3.0 预置音色与常用语种代码。

数据来源（2027-01-01 核对）：
https://docs.volcengine.com/docs/doubao-voice/voice-list-3-0-1
https://docs.volcengine.com/docs/doubao-voice/seed-tts-3-0-language-support
"""

from __future__ import annotations

from typing import NamedTuple


class Voice(NamedTuple):
    name: str
    voice_id: str
    language: str


# 名称、voice_id、音色标注语种
VOICES: tuple[Voice, ...] = (
    Voice("团子", "multi_female_tuanzi_v3_uranus_bigtts", "中文"),
    Voice("小天", "multi_male_taocheng_v3_uranus_bigtts", "中文"),
    Voice("云舟", "multi_male_m191_v3_uranus_bigtts", "中文"),
    Voice("知性女声", "multi_female_zhixingnv_v3_uranus_bigtts", "中文"),
    Voice("心灵鸡汤", "multi_female_xinlingjitang_v3_uranus_bigtts", "中文"),
    Voice("Jamie", "multi_male_jamie_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("温柔小雅", "multi_female_wenrouxiaoya_v3_uranus_bigtts", "中文"),
    Voice("悠悠君子", "multi_male_youyoujunzi_v3_uranus_bigtts", "中文"),
    Voice("温柔淑女", "multi_female_wenroushunv_v3_uranus_bigtts", "中文"),
    Voice("阳光青年", "multi_male_yangguangqingnian_v3_uranus_bigtts", "中文"),
    Voice("暖阳女声", "multi_female_kefunvsheng_v3_uranus_bigtts", "中文"),
    Voice("活力小满", "multi_female_huoliyingxiao_nv_v3_uranus_bigtts", "中文"),
    Voice("外呼凌凌", "multi_female_wenroucuishou_lingling_v3_uranus_bigtts", "中文"),
    Voice("客服婉君", "multi_female_jietingkefu_wanjun_v3_uranus_bigtts", "中文"),
    Voice("营销小楠", "multi_female_yingxiaokefu_xiaonan_v3_uranus_bigtts", "中文"),
    Voice("Sarah", "multi_female_sarah_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Megan", "multi_female_wenrouzhishijieshuonv_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Scarlet", "multi_female_scarlet_p1_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Ivy", "multi_female_lana_del_rey_parky_s_p1_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Jenny", "multi_female_jenny_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Tina老师", "multi_female_yingyujiaoxue_v3_uranus_bigtts", "中文"),
    Voice("Zendaya", "multi_female_zendaya_p1_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Sunny", "multi_female_myra_cmb_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Myra", "multi_female_myra_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Michael_Kevin", "multi_male_michael_kevin_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Hank", "multi_male_michael_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Mel", "multi_female_mel_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Kevin", "multi_male_kevin_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Josiah", "multi_male_josh_coery_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("儿童绘本", "multi_female_xiaoxue_v3_uranus_bigtts", "中文"),
    Voice("悬疑解说", "multi_male_xuanyijieshuo_v3_uranus_bigtts", "中文"),
    Voice("少儿故事", "multi_female_shaoergushi_v3_uranus_bigtts", "中文"),
    Voice("深夜播客", "multi_male_shenyeboke_v3_uranus_bigtts", "中文"),
    Voice("擎苍", "multi_male_qingcang_v3_uranus_bigtts", "中文"),
    Voice("Levi", "multi_male_m208_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Peter", "multi_male_audiobooknick_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Owen", "multi_male_mpho_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Tobias", "multi_male_benukaudiobook_v3_uranus_bigtts", "英语（英式口音）"),
    Voice("Marcus", "multi_male_marcus_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("TVB女声", "multi_female_tvbnv_v3_uranus_bigtts", "中文"),
    Voice("译制片男", "multi_male_yizhipiannan_v3_uranus_bigtts", "中文"),
    Voice("俏皮女声", "multi_female_qiaopinv_v3_uranus_bigtts", "中文"),
    Voice("猴哥", "multi_male_sunwukong_v3_uranus_bigtts", "中文"),
    Voice("佩奇猪", "multi_female_peiqi_v3_uranus_bigtts", "中文"),
    Voice("儒雅逸辰", "multi_male_ruyayichen_v3_uranus_bigtts", "中文"),
    Voice("黑猫侦探社咪仔", "multi_female_mizai_v3_uranus_bigtts", "中文"),
    Voice("亮嗓萌仔", "multi_male_liangsangmengzai_v3_uranus_bigtts", "中文"),
    Voice("流畅女声", "multi_female_liuchangnv_v3_uranus_bigtts", "中文"),
    Voice("懒音绵宝", "multi_male_lanyinmianbao_v3_uranus_bigtts", "中文"),
    Voice("春日部姐姐", "multi_female_chunribu_v3_uranus_bigtts", "中文"),
    Voice("小何", "multi_female_xiaohe_taiwan_v3_uranus_bigtts", "中文"),
    Voice("开朗弟弟", "multi_male_kailangdidi_v3_uranus_bigtts", "中文"),
    Voice("Tim", "multi_male_tim_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Stokie", "multi_female_stokie_v3_uranus_bigtts", "英语（英式口音）"),
    Voice("Lisa", "multi_female_lisa_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Grace", "multi_female_lisaamused_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Dacey", "multi_female_dacey_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Mpho", "multi_male_emompho_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Naomi", "multi_female_emosarah_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("长沙小湘", "multi_female_changshadialectfemalevoicedb_1_v3_uranus_bigtts", "长沙话"),
    Voice("粤语小滨", "multi_male_cantonesemalevoicedb_3_v3_uranus_bigtts", "粤语（香港口音）"),
    Voice("豫州小妮", "multi_female_henandialectfemalevoicedb_1_v3_uranus_bigtts", "河南话"),
    Voice("安逸川妹", "multi_female_sichuandialectfemalevoicedb_3_v3_uranus_bigtts", "四川话"),
    Voice("粤语小洁", "multi_female_cantonesefemalevoicedb_4_v3_uranus_bigtts", "粤语（香港口音）"),
    Voice("Sharron", "multi_female_sharron_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Rachel", "multi_female_rachel_p1_v3_uranus_bigtts", "英语（美式口音）"),
    Voice("Joker", "multi_male_joker_v3_uranus_bigtts", "英语（美式口音）"),
)

VOICE_BY_ID: dict[str, Voice] = {voice.voice_id: voice for voice in VOICES}

# GUI 下拉中常用的语种；输入框也允许手动填写其他受支持代码。
LANGUAGE_CHOICES: tuple[str, ...] = (
    "auto",
    "zh",
    "en",
    "en-GB",
    "yue",
    "ja",
    "ko",
    "fr",
    "de",
    "es",
    "ru",
    "zh-CN-x-beijing",
    "zh-CN-x-changsha",
    "zh-CN-x-dongbei",
    "zh-CN-x-henan",
    "zh-CN-x-sichuan",
    "zh-CN-x-shanghai",
    "zh-CN-x-taiwan",
)


def language_for_voice(voice: Voice) -> str:
    """返回该预置音色常用的推荐语种代码。"""
    label = voice.language
    if label == "中文":
        return "zh"
    if label.startswith("英语（英式"):
        return "en-GB"
    if label.startswith("英语"):
        return "en"
    if "粤语" in label:
        return "yue"
    if "长沙" in label:
        return "zh-CN-x-changsha"
    if "河南" in label:
        return "zh-CN-x-henan"
    if "四川" in label:
        return "zh-CN-x-sichuan"
    return "auto"

