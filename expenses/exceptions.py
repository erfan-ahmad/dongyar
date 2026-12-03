from rest_framework.views import exception_handler

FIELD_LABELS = {
    'title': 'عنوان',
    'amount': 'مبلغ',
    'purchase_date': 'تاریخ خرید',
    'expense_type': 'نوع هزینه',
    'payers': 'پرداخت‌کنندگان',
    'member': 'عضو',
    'household': 'خانوار',
    'name': 'نام',
    'group': 'گروه',
    'start_date': 'تاریخ شروع',
    'end_date': 'تاریخ پایان',
    'invite_code': 'کد دعوت',
    'username': 'نام کاربری',
    'password': 'رمز عبور',
    'from_member': 'پرداخت‌کننده',
    'to_member': 'دریافت‌کننده',
    'from_household': 'خانوار پرداخت‌کننده',
    'to_household': 'خانوار دریافت‌کننده',
}

COMMON_TRANSLATIONS = {
    'This field may not be blank.': 'این فیلد نمی‌تواند خالی باشد.',
    'This field is required.': 'پر کردن این فیلد الزامی است.',
    'This field may not be null.': 'این فیلد نمی‌تواند خالی باشد.',
    'A valid number is required.': 'لطفاً یک عدد معتبر وارد کنید.',
    'A valid integer is required.': 'لطفاً یک عدد صحیح وارد کنید.',
    'Not found.': 'مورد درخواستی پیدا نشد.',
    'Authentication credentials were not provided.': 'لطفاً ابتدا وارد حساب کاربری خود شوید.',
}


def _translate(msg: str) -> str:
    text = str(msg)
    if text in COMMON_TRANSLATIONS:
        return COMMON_TRANSLATIONS[text]
    if 'Invalid pk' in text or 'does not exist' in text:
        return 'گزینه انتخاب‌شده معتبر نیست یا هنوز عضوی ثبت نشده است.'
    if 'Ensure this value is greater than or equal to' in text:
        return 'مقدار واردشده باید بیشتر از صفر باشد.'
    if 'Date has wrong format' in text:
        return 'فرمت تاریخ واردشده معتبر نیست.'
    return text


def _flatten_errors(data, parent_key=None):
    messages = []
    if isinstance(data, list):
        for item in data:
            messages.extend(_flatten_errors(item, parent_key))
    elif isinstance(data, dict):
        for key, value in data.items():
            # کلیدهای عددی مثل "0" در آرایه payers را نمایش نده
            next_key = parent_key if str(key).isdigit() else key
            messages.extend(_flatten_errors(value, next_key))
    else:
        translated = _translate(data)
        if parent_key and parent_key not in ('detail', 'non_field_errors'):
            label = FIELD_LABELS.get(parent_key, parent_key)
            messages.append(f'{label}: {translated}')
        else:
            messages.append(translated)
    return messages


def custom_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is not None:
        messages = _flatten_errors(response.data)
        # حذف تکراری‌ها با حفظ ترتیب
        unique_msgs = list(dict.fromkeys(messages))
        response.data = {'detail': ' | '.join(unique_msgs) or 'خطایی در پردازش درخواست رخ داد.'}
    return response