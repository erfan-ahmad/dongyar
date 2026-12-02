from decimal import Decimal
from django.db.models import Exists, OuterRef, Q

from .models import Group, Expense, MembershipPeriod


class FinancialCalculationError(Exception):
    """خطای اختصاصی برای ناسازگاری‌های مالی در محاسبات گروه"""
    pass


def _to_toman_int(value: Decimal) -> int:
    """تبدیل و اعتبارسنجی مبلغ به عدد صحیح تومان"""
    if value % 1 != 0:
        raise FinancialCalculationError(f"مبلغ {value} باید عدد صحیح (تومان) باشد.")
    return int(value)


def get_active_members_on_date(group: Group, target_date, member_qs=None):
    """
    برگرداندن اعضای واجد شرایط در تاریخ خرید با استفاده از Exists/OuterRef
    تا هر دو شرط شروع و پایان دقیقاً روی یک بازه عضویت واحد بررسی شوند.
    """
    qs = member_qs if member_qs is not None else group.members.all()
    qs = qs.filter(group=group)

    active_period_subquery = MembershipPeriod.objects.filter(
        member=OuterRef('pk'),
        start_date__lte=target_date,
    ).filter(
        Q(end_date__isnull=True) | Q(end_date__gte=target_date)
    )

    return list(
        qs.annotate(is_active=Exists(active_period_subquery))
        .filter(is_active=True)
        .select_related('household')
        .order_by('id')  # ترتیب قطعی برای تخصیص باقی‌مانده تقسیم
    )


def get_eligible_members_for_expense(expense: Expense):
    """
    تعیین اعضای مشمول یک هزینه خاص بر اساس نوع هزینه و تاریخ خرید.
    """
    group = expense.group

    if expense.expense_type == Expense.ExpenseType.GENERAL:
        base_qs = group.members.all()
    elif expense.expense_type == Expense.ExpenseType.HOUSEHOLD:
        valid_household_ids = expense.beneficiary_households.filter(
            group=group
        ).values_list('id', flat=True)
        base_qs = group.members.filter(household_id__in=valid_household_ids)
    elif expense.expense_type == Expense.ExpenseType.CUSTOM_MEMBERS:
        base_qs = expense.beneficiary_members.filter(group=group)
    else:
        raise FinancialCalculationError(f"نوع هزینه نامعتبر است: {expense.expense_type}")

    return get_active_members_on_date(group, expense.purchase_date, member_qs=base_qs)


def allocate_amount_equally(total_amount: int, members: list) -> dict:
    """
    تقسیم دقیق مبلغ صحیح (تومان) بین اعضای واجد شرایط با ترتیب قطعی.
    تضمین می‌کند مجموع سهم‌ها دقیقاً برابر total_amount باشد.
    """
    count = len(members)
    if count == 0:
        raise FinancialCalculationError("هیچ عضو واجد شرایطی برای تقسیم هزینه یافت نشد.")

    base_share, remainder = divmod(total_amount, count)
    shares = {}

    for index, member in enumerate(members):
        extra = 1 if index < remainder else 0
        shares[member.id] = base_share + extra

    # کنترل نهایی برابری مجموع سهم‌ها با مبلغ کل
    if sum(shares.values()) != total_amount:
        raise FinancialCalculationError("خطای داخلی: مجموع سهم‌های تخصیص‌یافته با مبلغ هزینه برابر نیست.")

    return shares


def calculate_minimum_transactions(balances: dict) -> list:
    """
    محاسبه پیشنهاد تسویه با الگوریتم Greedy روی مقادیر دقیق صحیح (تومان) با تلرانس صفر.
    ورودی balances: {entity_id: {'name': str, 'balance': int}}
    """
    total_balance = sum(data['balance'] for data in balances.values())
    if total_balance != 0:
        raise FinancialCalculationError(
            f"تراز مالی گروه نامتوازن است! مجموع ترازها باید صفر باشد اما {total_balance} تومان است."
        )

    creditors = []
    debtors = []

    for entity_id, data in balances.items():
        bal = data['balance']
        if bal > 0:
            creditors.append({'id': entity_id, 'name': data['name'], 'amount': bal})
        elif bal < 0:
            debtors.append({'id': entity_id, 'name': data['name'], 'amount': -bal})

    creditors.sort(key=lambda x: (-x['amount'], x['id']))
    debtors.sort(key=lambda x: (-x['amount'], x['id']))

    transactions = []
    i, j = 0, 0

    while i < len(debtors) and j < len(creditors):
        debtor = debtors[i]
        creditor = creditors[j]

        transfer_amount = min(debtor['amount'], creditor['amount'])
        if transfer_amount > 0:
            transactions.append({
                'from_id': debtor['id'],
                'from_name': debtor['name'],
                'to_id': creditor['id'],
                'to_name': creditor['name'],
                'amount': transfer_amount,
            })

        debtor['amount'] -= transfer_amount
        creditor['amount'] -= transfer_amount

        if debtor['amount'] == 0:
            i += 1
        if creditor['amount'] == 0:
            j += 1

    # کنترل نهایی صفر شدن تمام بدهی‌ها و طلب‌ها
    if any(d['amount'] != 0 for d in debtors) or any(c['amount'] != 0 for c in creditors):
        raise FinancialCalculationError("خطای داخلی: تمام بدهی‌ها و طلب‌ها در الگوریتم تسویه صفر نشدند.")

    return transactions


def calculate_group_financial_report(group: Group) -> dict:
    """
    محاسبه کامل، دقیق و دینامیک گزارش مالی گروه.
    """
    is_family = (group.group_type == Group.GroupType.FAMILY)

    members = list(group.members.select_related('household').all())
    households = list(group.households.all()) if is_family else []

    member_stats = {
        m.id: {
            'id': m.id,
            'name': m.name,
            'household_id': m.household_id,
            'household_name': m.household.name if m.household else None,
            'total_share': 0,
            'total_paid': 0,
            'settlements_sent': 0,
            'settlements_received': 0,
        }
        for m in members
    }

    household_stats = {
        h.id: {
            'id': h.id,
            'name': h.name,
            'total_share': 0,
            'total_paid': 0,
            'settlements_sent': 0,
            'settlements_received': 0,
        }
        for h in households
    }

    total_group_expenses = 0

    expenses = group.expenses.prefetch_related(
        'payers__member__household',
        'beneficiary_households',
        'beneficiary_members',
    ).all()

    for expense in expenses:
        expense_amount = _to_toman_int(expense.amount)
        total_group_expenses += expense_amount

        # ۱. بررسی و ثبت پرداخت‌کنندگان
        payers = list(expense.payers.all())
        payers_sum = 0
        for payer in payers:
            if payer.member_id not in member_stats:
                raise FinancialCalculationError(
                    f"پرداخت‌کننده هزینه «{expense.title}» متعلق به این گروه نیست."
                )
            p_amount = _to_toman_int(payer.amount)
            payers_sum += p_amount
            member_stats[payer.member_id]['total_paid'] += p_amount

            if is_family:
                h_id = payer.member.household_id
                if h_id not in household_stats:
                    raise FinancialCalculationError(
                        f"پرداخت‌کننده «{payer.member.name}» به هیچ خانوار معتبری متصل نیست."
                    )
                household_stats[h_id]['total_paid'] += p_amount

        if payers_sum != expense_amount:
            raise FinancialCalculationError(
                f"مجموع پرداختی‌های هزینه «{expense.title}» ({payers_sum}) با مبلغ کل ({expense_amount}) برابر نیست."
            )

        # ۲. محاسبه سهم اعضای واجد شرایط
        eligible_members = get_eligible_members_for_expense(expense)
        if not eligible_members:
            raise FinancialCalculationError(
                f"هزینه «{expense.title}» در تاریخ {expense.purchase_date} هیچ عضو واجد شرایطی ندارد."
            )

        shares = allocate_amount_equally(expense_amount, eligible_members)
        for m in eligible_members:
            share = shares[m.id]
            member_stats[m.id]['total_share'] += share
            if is_family:
                if m.household_id not in household_stats:
                    raise FinancialCalculationError(
                        f"عضو «{m.name}» در گروه خانوادگی به خانوار معتبر متصل نیست."
                    )
                household_stats[m.household_id]['total_share'] += share

    # ۳. اعمال پرداخت‌های تسویه میان‌سفر
    for st in group.settlements.all():
        st_amount = _to_toman_int(st.amount)
        if is_family:
            if st.from_household_id not in household_stats or st.to_household_id not in household_stats:
                raise FinancialCalculationError("خانوار مبدأ یا مقصد در تسویه متعلق به این گروه نیست.")
            household_stats[st.from_household_id]['settlements_sent'] += st_amount
            household_stats[st.to_household_id]['settlements_received'] += st_amount
        else:
            if st.from_member_id not in member_stats or st.to_member_id not in member_stats:
                raise FinancialCalculationError("عضو مبدأ یا مقصد در تسویه متعلق به این گروه نیست.")
            member_stats[st.from_member_id]['settlements_sent'] += st_amount
            member_stats[st.to_member_id]['settlements_received'] += st_amount

    # ۴. محاسبه تراز نهایی واحد تسویه
    raw_balances = {}
    entity_summary = []
    source_stats = household_stats if is_family else member_stats

    for entity_id, data in source_stats.items():
        balance = (
            data['total_paid'] + data['settlements_sent']
            - data['total_share'] - data['settlements_received']
        )
        raw_balances[entity_id] = {'name': data['name'], 'balance': balance}
        entity_summary.append({
            'id': entity_id,
            'name': data['name'],
            'total_share': data['total_share'],
            'total_paid': data['total_paid'],
            'settlements_sent': data['settlements_sent'],
            'settlements_received': data['settlements_received'],
            'balance': balance,
        })

    # ۵. محاسبه پیشنهاد تسویه (شامل کنترل تراز صفر)
    suggested_settlements = calculate_minimum_transactions(raw_balances)

    members_report = [
        {
            'id': m['id'],
            'name': m['name'],
            'household_id': m['household_id'],
            'household_name': m['household_name'],
            'total_share': m['total_share'],
            'total_paid': m['total_paid'],
        }
        for m in member_stats.values()
    ]

    return {
        'group_id': group.id,
        'group_name': group.name,
        'group_type': group.group_type,
        'total_expenses': total_group_expenses,
        'billing_unit': 'HOUSEHOLD' if is_family else 'MEMBER',
        'balances': entity_summary,
        'members_detail': members_report,
        'suggested_settlements': suggested_settlements,
    }