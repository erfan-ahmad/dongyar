import uuid
from decimal import Decimal
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
import secrets
import string

def generate_invite_code():
    return ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))


class Group(models.Model):
    class GroupType(models.TextChoices):
        FAMILY = 'FAMILY', 'خانوادگی'
        NORMAL = 'NORMAL', 'عادی'

    name = models.CharField(max_length=150)
    group_type = models.CharField(
        max_length=10,
        choices=GroupType.choices,
        default=GroupType.NORMAL,
    )
    invite_code = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='created_groups',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.get_group_type_display()})"

    invite_code = models.CharField(max_length=12, unique=True, null=True, blank=True)
    allowed_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name='joined_groups',
        blank=True,
    )

    def save(self, *args, **kwargs):
        if not self.invite_code:
            code = generate_invite_code()
            while Group.objects.filter(invite_code=code).exists():
                code = generate_invite_code()
            self.invite_code = code
        super().save(*args, **kwargs)


class Household(models.Model):
    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name='households',
    )
    name = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['group', 'name'],
                name='unique_household_name_per_group',
            )
        ]

    def clean(self):
        if self.group.group_type != Group.GroupType.FAMILY:
            raise ValidationError("امکان تعریف خانوار فقط در گروه‌های خانوادگی وجود دارد.")

    def __str__(self):
        return f"{self.name} - {self.group.name}"


class Member(models.Model):
    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name='members',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='group_memberships',
    )
    household = models.ForeignKey(
        Household,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='members',
    )
    name = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['group', 'user'],
                condition=Q(user__isnull=False),
                name='unique_user_per_group',
            )
        ]

    def clean(self):
        if self.group.group_type == Group.GroupType.FAMILY:
            if not self.household:
                raise ValidationError("در گروه خانوادگی، هر عضو باید به یک خانوار متصل باشد.")
            if self.household.group_id != self.group_id:
                raise ValidationError("خانوار انتخاب‌شده متعلق به این گروه نیست.")
        else:
            if self.household is not None:
                raise ValidationError("در گروه عادی نمی‌توان عضو را به خانوار متصل کرد.")

    def __str__(self):
        return f"{self.name} ({self.group.name})"


class MembershipPeriod(models.Model):
    member = models.ForeignKey(
        Member,
        on_delete=models.CASCADE,
        related_name='periods',
    )
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ['start_date']

    def clean(self):
        if self.end_date and self.end_date < self.start_date:
            raise ValidationError("تاریخ خروج نمی‌تواند قبل از تاریخ ورود باشد.")

        # جلوگیری از همپوشانی بازه‌های حضور یک عضو
        overlapping = MembershipPeriod.objects.filter(member=self.member).exclude(pk=self.pk)
        for period in overlapping:
            # اگر بازه قبلی هنوز باز است و بازه جدید بعد از شروع آن است (یا برعکس)
            p_end = period.end_date
            s_end = self.end_date

            if (p_end is None or self.start_date <= p_end) and (s_end is None or period.start_date <= s_end):
                raise ValidationError("بازه زمانی حضور با بازه دیگری از همین عضو همپوشانی دارد.")

    def __str__(self):
        end_str = self.end_date.isoformat() if self.end_date else "اکنون"
        return f"{self.member.name}: {self.start_date.isoformat()} تا {end_str}"


class Expense(models.Model):
    class ExpenseType(models.TextChoices):
        GENERAL = 'GENERAL', 'عمومی گروه'
        HOUSEHOLD = 'HOUSEHOLD', 'مخصوص یک یا چند خانوار'
        CUSTOM_MEMBERS = 'CUSTOM_MEMBERS', 'مشترک چند عضو'

    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name='expenses',
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    purchase_date = models.DateField()
    expense_type = models.CharField(
        max_length=20,
        choices=ExpenseType.choices,
        default=ExpenseType.GENERAL,
    )
    beneficiary_households = models.ManyToManyField(
        Household,
        blank=True,
        related_name='expenses',
    )
    beneficiary_members = models.ManyToManyField(
        Member,
        blank=True,
        related_name='expenses',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='created_expenses',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-purchase_date', '-created_at']

    def clean(self):
        if self.group.group_type == Group.GroupType.FAMILY and self.expense_type == self.ExpenseType.CUSTOM_MEMBERS:
            raise ValidationError("در گروه خانوادگی، نوع هزینه باید عمومی یا خانواری باشد.")
        if self.group.group_type == Group.GroupType.NORMAL and self.expense_type == self.ExpenseType.HOUSEHOLD:
            raise ValidationError("در گروه عادی، امکان ثبت هزینه خانواری وجود ندارد.")

    def __str__(self):
        return f"{self.title} - {self.amount} تومان"


class ExpensePayer(models.Model):
    expense = models.ForeignKey(
        Expense,
        on_delete=models.CASCADE,
        related_name='payers',
    )
    member = models.ForeignKey(
        Member,
        on_delete=models.PROTECT,
        related_name='paid_expenses',
    )
    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )

    def clean(self):
        if self.member.group_id != self.expense.group_id:
            raise ValidationError("پرداخت‌کننده باید عضو همین گروه باشد.")

    def __str__(self):
        return f"{self.member.name} -> {self.amount} تومان ({self.expense.title})"


class SettlementPayment(models.Model):
    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name='settlements',
    )
    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    date = models.DateField()
    note = models.CharField(max_length=255, blank=True)

    # برای گروه عادی
    from_member = models.ForeignKey(
        Member,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='settlements_sent',
    )
    to_member = models.ForeignKey(
        Member,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='settlements_received',
    )

    # برای گروه خانوادگی
    from_household = models.ForeignKey(
        Household,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='settlements_sent',
    )
    to_household = models.ForeignKey(
        Household,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='settlements_received',
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='created_settlements',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-created_at']

    def clean(self):
        if self.group.group_type == Group.GroupType.FAMILY:
            if not self.from_household or not self.to_household:
                raise ValidationError("در گروه خانوادگی، خانوار مبدأ و مقصد باید مشخص باشند.")
            if self.from_household_id == self.to_household_id:
                raise ValidationError("خانوار مبدأ و مقصد نمی‌توانند یکسان باشند.")
            if self.from_member or self.to_member:
                raise ValidationError("در گروه خانوادگی تسویه فقط بین خانوارها ثبت می‌شود.")
        else:
            if not self.from_member or not self.to_member:
                raise ValidationError("در گروه عادی، عضو مبدأ و مقصد باید مشخص باشند.")
            if self.from_member_id == self.to_member_id:
                raise ValidationError("عضو مبدأ و مقصد نمی‌توانند یکسان باشند.")
            if self.from_household or self.to_household:
                raise ValidationError("در گروه عادی تسویه فقط بین افراد ثبت می‌شود.")

    def __str__(self):
        if self.group.group_type == Group.GroupType.FAMILY:
            return f"{self.from_household.name} -> {self.to_household.name}: {self.amount}"
        return f"{self.from_member.name} -> {self.to_member.name}: {self.amount}"