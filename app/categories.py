CATEGORY_RULES = [
    {
        "name": "滋补营养品",
        "listing_required": ["食品经营许可证"],
        "qual_uploads": ["营业执照", "食品经营许可证"],
        "requires_deposit": False,
    },
    {
        "name": "奢侈品",
        "listing_required": ["品牌授权"],
        "qual_uploads": ["营业执照", "品牌授权书"],
        "requires_deposit": False,
    },
    {
        "name": "翡翠原石",
        "listing_required": ["鉴定证书", "保证金已缴"],
        "qual_uploads": ["营业执照", "鉴定证书"],
        "requires_deposit": True,
    },
    {
        "name": "翡翠成品",
        "listing_required": ["鉴定证书"],
        "qual_uploads": ["营业执照", "鉴定证书"],
        "requires_deposit": False,
    },
    {
        "name": "和田玉",
        "listing_required": ["鉴定证书"],
        "qual_uploads": ["营业执照", "鉴定证书"],
        "requires_deposit": False,
    },
    {
        "name": "琥珀蜜蜡",
        "listing_required": ["鉴定证书"],
        "qual_uploads": ["营业执照", "鉴定证书"],
        "requires_deposit": False,
    },
    {
        "name": "南红玛瑙",
        "listing_required": ["鉴定证书"],
        "qual_uploads": ["营业执照", "鉴定证书"],
        "requires_deposit": False,
    },
    {
        "name": "绿松石",
        "listing_required": ["鉴定证书"],
        "qual_uploads": ["营业执照", "鉴定证书"],
        "requires_deposit": False,
    },
    {
        "name": "文玩核桃",
        "listing_required": ["质检报告"],
        "qual_uploads": ["营业执照", "质检报告"],
        "requires_deposit": False,
    },
    {
        "name": "菩提佛珠",
        "listing_required": ["质检报告"],
        "qual_uploads": ["营业执照", "质检报告"],
        "requires_deposit": False,
    },
    {
        "name": "古董钟表",
        "listing_required": ["鉴定证书"],
        "qual_uploads": ["营业执照", "鉴定证书"],
        "requires_deposit": False,
    },
    {
        "name": "书画篆刻",
        "listing_required": ["鉴定证书"],
        "qual_uploads": ["营业执照", "鉴定证书"],
        "requires_deposit": False,
    },
    {
        "name": "紫砂陶瓷",
        "listing_required": ["鉴定证书"],
        "qual_uploads": ["营业执照", "鉴定证书"],
        "requires_deposit": False,
    },
    {
        "name": "钱币邮票",
        "listing_required": ["鉴定证书"],
        "qual_uploads": ["营业执照", "鉴定证书"],
        "requires_deposit": False,
    },
    {
        "name": "古籍善本",
        "listing_required": ["鉴定证书"],
        "qual_uploads": ["营业执照", "鉴定证书"],
        "requires_deposit": False,
    },
]

CATEGORY_NAMES = [c["name"] for c in CATEGORY_RULES]
CATEGORY_RULE_BY_NAME = {c["name"]: c for c in CATEGORY_RULES}
LISTING_REQUIRED = {c["name"]: c["listing_required"] for c in CATEGORY_RULES}
QUAL_UPLOADS = {c["name"]: c["qual_uploads"] for c in CATEGORY_RULES}
REQUIRES_DEPOSIT = {c["name"]: c["requires_deposit"] for c in CATEGORY_RULES}

# 资质上传文件的中文名称 -> 状态字段名
DOC_FLAGS = {
    "营业执照": "has_business_license",
    "食品经营许可证": "has_food_license",
    "品牌授权书": "has_brand_auth",
    "质检报告": "has_test_report",
    "鉴定证书": "has_appraisal_cert",
}
