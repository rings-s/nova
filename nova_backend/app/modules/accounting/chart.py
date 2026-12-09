"""accounting · DOMAIN layer — the chart of accounts every business starts with.

Pure data. Codes follow the usual Saudi (SOCPA-style) numbering: 1 assets,
2 liabilities, 3 equity, 4 revenue, 5 cost of services, 6 operating expenses,
7 other. Every account here has a `system_key`, the stable name the posting
rules use, so an owner may rename an account or renumber nothing and the
automatic entries still land in the right place.

Expense categories are simply expense accounts: an expense is posted to the
account it belongs in, so there is one list to keep, not two.
"""

from dataclasses import dataclass

from app.modules.accounting.domain import AccountGroup


@dataclass(frozen=True)
class ChartAccount:
    key: str
    code: str
    name_en: str
    name_ar: str
    group: AccountGroup
    is_cash: bool = False
    #: Offered as an expense category on the expense form.
    expense_category: bool = False


G = AccountGroup

#: The seed. Order is the order the chart is shown in.
STANDARD_CHART: tuple[ChartAccount, ...] = (
    # --- assets --------------------------------------------------------------
    ChartAccount("cash", "1110", "Cash on hand", "النقدية في الصندوق", G.CURRENT_ASSET, True),
    ChartAccount("bank", "1120", "Bank", "البنك", G.CURRENT_ASSET, True),
    ChartAccount(
        "card_clearing",
        "1130",
        "Card terminal clearing",
        "مدفوعات الشبكة تحت التسوية",
        G.CURRENT_ASSET,
    ),
    ChartAccount(
        "due_from_nuvyra",
        "1140",
        "Due from Nuvyra (online payments)",
        "مستحقات لدى نوفيرا (المدفوعات الإلكترونية)",
        G.CURRENT_ASSET,
    ),
    ChartAccount("receivables", "1150", "Customer receivables", "ذمم العملاء", G.CURRENT_ASSET),
    ChartAccount("input_vat", "1200", "Input VAT", "ضريبة المدخلات", G.CURRENT_ASSET),
    ChartAccount(
        "vat_refundable",
        "1210",
        "VAT refundable from ZATCA",
        "ضريبة مستردة من هيئة الزكاة والضريبة والجمارك",
        G.CURRENT_ASSET,
    ),
    ChartAccount("prepaid", "1300", "Prepaid expenses", "مصروفات مدفوعة مقدمًا", G.CURRENT_ASSET),
    ChartAccount("inventory", "1400", "Supplies inventory", "مخزون المستلزمات", G.CURRENT_ASSET),
    ChartAccount(
        "equipment", "1500", "Equipment and fit-out", "المعدات والتجهيزات", G.NON_CURRENT_ASSET
    ),
    ChartAccount(
        "accumulated_depreciation",
        "1590",
        "Accumulated depreciation",
        "مجمع الإهلاك",
        G.NON_CURRENT_ASSET,
    ),
    # --- liabilities ---------------------------------------------------------
    ChartAccount("payables", "2100", "Accounts payable", "ذمم الموردين", G.CURRENT_LIABILITY),
    ChartAccount("due_to_nuvyra", "2110", "Due to Nuvyra", "مستحقات نوفيرا", G.CURRENT_LIABILITY),
    ChartAccount("output_vat", "2200", "Output VAT", "ضريبة المخرجات", G.CURRENT_LIABILITY),
    ChartAccount(
        "vat_payable",
        "2220",
        "VAT payable to ZATCA",
        "ضريبة مستحقة لهيئة الزكاة والضريبة والجمارك",
        G.CURRENT_LIABILITY,
    ),
    ChartAccount(
        "customer_deposits", "2300", "Customer deposits", "عربون العملاء", G.CURRENT_LIABILITY
    ),
    ChartAccount(
        "commissions_payable",
        "2400",
        "Provider commissions payable",
        "عمولات مستحقة لمقدمي الخدمة",
        G.CURRENT_LIABILITY,
    ),
    ChartAccount("tips_payable", "2410", "Tips payable", "إكراميات مستحقة", G.CURRENT_LIABILITY),
    ChartAccount(
        "accrued_expenses", "2500", "Accrued expenses", "مصروفات مستحقة", G.CURRENT_LIABILITY
    ),
    # --- equity --------------------------------------------------------------
    ChartAccount("owner_capital", "3100", "Owner's capital", "رأس مال المالك", G.EQUITY),
    ChartAccount("owner_drawings", "3200", "Owner's drawings", "مسحوبات المالك", G.EQUITY),
    ChartAccount("retained_earnings", "3300", "Retained earnings", "الأرباح المبقاة", G.EQUITY),
    ChartAccount(
        "opening_balance_equity",
        "3900",
        "Opening balance equity",
        "حقوق ملكية الأرصدة الافتتاحية",
        G.EQUITY,
    ),
    # --- revenue -------------------------------------------------------------
    ChartAccount("service_revenue", "4100", "Service revenue", "إيرادات الخدمات", G.REVENUE),
    ChartAccount("cancellation_fees", "4200", "Cancellation fees", "رسوم الإلغاء", G.REVENUE),
    ChartAccount("other_income", "4800", "Other income", "إيرادات أخرى", G.REVENUE),
    ChartAccount("discounts", "4900", "Discounts given", "الخصومات الممنوحة", G.CONTRA_REVENUE),
    ChartAccount("sales_returns", "4910", "Sales returns", "مردودات المبيعات", G.CONTRA_REVENUE),
    # --- cost of services ----------------------------------------------------
    ChartAccount(
        "provider_commissions",
        "5100",
        "Provider commissions",
        "عمولات مقدمي الخدمة",
        G.COST_OF_SERVICES,
    ),
    ChartAccount(
        "supplies_used",
        "5200",
        "Products and supplies used",
        "المنتجات والمستلزمات المستهلكة",
        G.COST_OF_SERVICES,
        expense_category=True,
    ),
    # --- operating expenses --------------------------------------------------
    ChartAccount("rent", "6100", "Rent", "الإيجار", G.OPERATING_EXPENSE, expense_category=True),
    ChartAccount(
        "utilities",
        "6110",
        "Electricity, water and internet",
        "الكهرباء والماء والإنترنت",
        G.OPERATING_EXPENSE,
        expense_category=True,
    ),
    ChartAccount(
        "salaries",
        "6120",
        "Salaries and wages",
        "الرواتب والأجور",
        G.OPERATING_EXPENSE,
        expense_category=True,
    ),
    ChartAccount(
        "marketing",
        "6200",
        "Marketing and advertising",
        "التسويق والإعلان",
        G.OPERATING_EXPENSE,
        expense_category=True,
    ),
    ChartAccount(
        "nuvyra_subscription",
        "6300",
        "Nuvyra subscription",
        "اشتراك نوفيرا",
        G.OPERATING_EXPENSE,
    ),
    ChartAccount(
        "nuvyra_commission",
        "6310",
        "Nuvyra marketplace commission",
        "عمولة سوق نوفيرا",
        G.OPERATING_EXPENSE,
    ),
    ChartAccount(
        "processing_fees",
        "6320",
        "Payment processing fees",
        "رسوم معالجة المدفوعات",
        G.OPERATING_EXPENSE,
    ),
    ChartAccount(
        "supplies",
        "6400",
        "Salon supplies",
        "مستلزمات الصالون",
        G.OPERATING_EXPENSE,
        expense_category=True,
    ),
    ChartAccount(
        "repairs",
        "6500",
        "Repairs and maintenance",
        "الإصلاح والصيانة",
        G.OPERATING_EXPENSE,
        expense_category=True,
    ),
    ChartAccount(
        "professional_fees",
        "6600",
        "Professional fees",
        "أتعاب مهنية",
        G.OPERATING_EXPENSE,
        expense_category=True,
    ),
    ChartAccount(
        "government_fees",
        "6700",
        "Government fees and licences",
        "الرسوم الحكومية والتراخيص",
        G.OPERATING_EXPENSE,
        expense_category=True,
    ),
    ChartAccount(
        "bank_charges",
        "6800",
        "Bank and card charges",
        "الرسوم البنكية ورسوم الشبكة",
        G.OPERATING_EXPENSE,
        expense_category=True,
    ),
    ChartAccount(
        "depreciation",
        "6850",
        "Depreciation",
        "الإهلاك",
        G.OPERATING_EXPENSE,
    ),
    ChartAccount(
        "other_expenses",
        "6900",
        "Other expenses",
        "مصروفات أخرى",
        G.OPERATING_EXPENSE,
        expense_category=True,
    ),
    # --- other ---------------------------------------------------------------
    ChartAccount(
        "cash_over_short", "7100", "Cash over and short", "فروقات الصندوق", G.OTHER_EXPENSE
    ),
    ChartAccount("rounding", "7200", "Rounding differences", "فروقات التقريب", G.OTHER_EXPENSE),
)

SYSTEM_KEYS = frozenset(account.key for account in STANDARD_CHART)
EXPENSE_CATEGORY_KEYS = frozenset(a.key for a in STANDARD_CHART if a.expense_category)


def chart_account(key: str) -> ChartAccount:
    for account in STANDARD_CHART:
        if account.key == key:
            return account
    raise KeyError(key)


__all__ = [
    "EXPENSE_CATEGORY_KEYS",
    "STANDARD_CHART",
    "SYSTEM_KEYS",
    "ChartAccount",
    "chart_account",
]
