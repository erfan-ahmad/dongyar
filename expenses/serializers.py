from decimal import Decimal
from django.db import transaction
from rest_framework import serializers

from .models import (
    Group,
    Household,
    Member,
    MembershipPeriod,
    Expense,
    ExpensePayer,
    SettlementPayment,
)
from .services import get_active_members_on_date


def validate_toman_amount(value: Decimal):
    if value <= 0 or value % 1 != 0:
        raise serializers.ValidationError("مبلغ باید عدد صحیح و بزرگ‌تر از صفر (تومان) باشد.")
    return value

class GroupSerializer(serializers.ModelSerializer):
    class Meta:
        model = Group
        fields = ['id', 'name', 'group_type', 'invite_code', 'created_by', 'created_at']
        read_only_fields = ['id', 'invite_code', 'created_by', 'created_at']

class HouseholdSerializer(serializers.ModelSerializer):
    class Meta:
        model = Household
        fields = ['id', 'group', 'name', 'created_at']
        read_only_fields = ['id', 'created_at']

    def validate_group(self, group):
        if group.group_type != Group.GroupType.FAMILY:
            raise serializers.ValidationError("امکان تعریف خانوار فقط در گروه‌های خانوادگی وجود دارد.")
        return group


class MembershipPeriodSerializer(serializers.ModelSerializer):
    class Meta:
        model = MembershipPeriod
        fields = ['id', 'member', 'start_date', 'end_date']
        read_only_fields = ['id']

    def validate(self, attrs):
        member = attrs.get('member', getattr(self.instance, 'member', None))
        start_date = attrs.get('start_date', getattr(self.instance, 'start_date', None))
        end_date = attrs.get('end_date', getattr(self.instance, 'end_date', None))

        if end_date and end_date < start_date:
            raise serializers.ValidationError("تاریخ خروج نمی‌تواند قبل از تاریخ ورود باشد.")

        qs = MembershipPeriod.objects.filter(member=member)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)

        for p in qs:
            if (p.end_date is None or start_date <= p.end_date) and (end_date is None or p.start_date <= end_date):
                raise serializers.ValidationError("این بازه زمانی با بازه دیگری از همین عضو همپوشانی دارد.")

        return attrs


class MemberSerializer(serializers.ModelSerializer):
    periods = MembershipPeriodSerializer(many=True, read_only=True)
    initial_start_date = serializers.DateField(write_only=True, required=True)

    class Meta:
        model = Member
        fields = ['id', 'group', 'user', 'household', 'name', 'initial_start_date', 'periods', 'created_at']
        read_only_fields = ['id', 'created_at']

    def validate(self, attrs):
        group = attrs.get('group', getattr(self.instance, 'group', None))
        household = attrs.get('household', getattr(self.instance, 'household', None))

        # جلوگیری از تغییر خانوار عضو پس از ثبت (برای حفظ صحت تاریخچه)
        if self.instance and 'household' in attrs and attrs['household'] != self.instance.household:
            raise serializers.ValidationError("تغییر خانوار عضو پس از ثبت‌نام امکان‌پذیر نیست.")

        if group.group_type == Group.GroupType.FAMILY:
            if not household:
                raise serializers.ValidationError("در گروه خانوادگی، انتخاب خانوار برای عضو الزامی است.")
            if household.group_id != group.id:
                raise serializers.ValidationError("خانوار انتخاب‌شده متعلق به این گروه نیست.")
        else:
            if household is not None:
                raise serializers.ValidationError("در گروه عادی نمی‌توان عضو را به خانوار متصل کرد.")

        return attrs

    @transaction.atomic
    def create(self, validated_data):
        start_date = validated_data.pop('initial_start_date')
        member = super().create(validated_data)
        MembershipPeriod.objects.create(member=member, start_date=start_date)
        return member


class ExpensePayerSerializer(serializers.ModelSerializer):
    member_name = serializers.CharField(source='member.name', read_only=True)
    amount = serializers.DecimalField(max_digits=14, decimal_places=2, validators=[validate_toman_amount])

    class Meta:
        model = ExpensePayer
        fields = ['id', 'member', 'member_name', 'amount']
        read_only_fields = ['id', 'member_name']


class ExpenseSerializer(serializers.ModelSerializer):
    payers = ExpensePayerSerializer(many=True)
    amount = serializers.DecimalField(max_digits=14, decimal_places=2, validators=[validate_toman_amount])

    class Meta:
        model = Expense
        fields = [
            'id', 'group', 'title', 'description', 'amount', 'purchase_date',
            'expense_type', 'beneficiary_households', 'beneficiary_members',
            'payers', 'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_by', 'created_at', 'updated_at']

    def validate(self, attrs):
        group = attrs.get('group', getattr(self.instance, 'group', None))
        amount = attrs.get('amount', getattr(self.instance, 'amount', None))
        purchase_date = attrs.get('purchase_date', getattr(self.instance, 'purchase_date', None))
        expense_type = attrs.get('expense_type', getattr(self.instance, 'expense_type', None))
        payers = attrs.get('payers')
        beneficiary_households = attrs.get('beneficiary_households', [])
        beneficiary_members = attrs.get('beneficiary_members', [])

        # ۱. بررسی تطابق نوع هزینه با نوع گروه
        if group.group_type == Group.GroupType.FAMILY and expense_type == Expense.ExpenseType.CUSTOM_MEMBERS:
            raise serializers.ValidationError("در گروه خانوادگی، نوع هزینه باید عمومی یا خانواری باشد.")
        if group.group_type == Group.GroupType.NORMAL and expense_type == Expense.ExpenseType.HOUSEHOLD:
            raise serializers.ValidationError("در گروه عادی امکان ثبت هزینه خانواری وجود ندارد.")

        # ۲. بررسی پرداخت‌کنندگان و برابری مجموع با مبلغ کل
        if payers is not None:
            if not payers:
                raise serializers.ValidationError("حداقل یک پرداخت‌کننده باید مشخص شود.")
            total_paid = sum(p['amount'] for p in payers)
            if total_paid != amount:
                raise serializers.ValidationError(
                    f"مجموع پرداخت‌کنندگان ({int(total_paid)}) باید دقیقاً برابر مبلغ کل هزینه ({int(amount)}) باشد."
                )
            for p in payers:
                if p['member'].group_id != group.id:
                    raise serializers.ValidationError("همه پرداخت‌کنندگان باید عضو همین گروه باشند.")

        # ۳. بررسی وجود حداقل یک عضو واجد شرایط در تاریخ خرید (جلوگیری از تقسیم بر صفر)
        if expense_type == Expense.ExpenseType.GENERAL:
            base_qs = group.members.all()
        elif expense_type == Expense.ExpenseType.HOUSEHOLD:
            if not beneficiary_households:
                raise serializers.ValidationError("برای هزینه خانواری، حداقل یک خانوار باید انتخاب شود.")
            if any(h.group_id != group.id for h in beneficiary_households):
                raise serializers.ValidationError("خانوارهای انتخاب‌شده باید متعلق به همین گروه باشند.")
            base_qs = group.members.filter(household__in=beneficiary_households)
        else:  # CUSTOM_MEMBERS
            if not beneficiary_members:
                raise serializers.ValidationError("برای هزینه مشترک، حداقل یک عضو باید انتخاب شود.")
            if any(m.group_id != group.id for m in beneficiary_members):
                raise serializers.ValidationError("اعضای انتخاب‌شده باید متعلق به همین گروه باشند.")
            base_qs = group.members.filter(id__in=[m.id for m in beneficiary_members])

        active_members = get_active_members_on_date(group, purchase_date, member_qs=base_qs)
        if not active_members:
            raise serializers.ValidationError(
                f"در تاریخ {purchase_date} هیچ عضو واجد شرایطی برای این هزینه حضور نداشته است."
            )

        return attrs

    @transaction.atomic
    def create(self, validated_data):
        payers_data = validated_data.pop('payers')
        beneficiary_households = validated_data.pop('beneficiary_households', [])
        beneficiary_members = validated_data.pop('beneficiary_members', [])

        expense = Expense.objects.create(**validated_data)
        if beneficiary_households:
            expense.beneficiary_households.set(beneficiary_households)
        if beneficiary_members:
            expense.beneficiary_members.set(beneficiary_members)

        for payer in payers_data:
            ExpensePayer.objects.create(expense=expense, **payer)

        return expense

    @transaction.atomic
    def update(self, instance, validated_data):
        payers_data = validated_data.pop('payers', None)
        beneficiary_households = validated_data.pop('beneficiary_households', None)
        beneficiary_members = validated_data.pop('beneficiary_members', None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if beneficiary_households is not None:
            instance.beneficiary_households.set(beneficiary_households)
        if beneficiary_members is not None:
            instance.beneficiary_members.set(beneficiary_members)

        if payers_data is not None:
            instance.payers.all().delete()
            for payer in payers_data:
                ExpensePayer.objects.create(expense=instance, **payer)

        return instance


class SettlementPaymentSerializer(serializers.ModelSerializer):
    amount = serializers.DecimalField(max_digits=14, decimal_places=2, validators=[validate_toman_amount])

    class Meta:
        model = SettlementPayment
        fields = [
            'id', 'group', 'amount', 'date', 'note',
            'from_member', 'to_member', 'from_household', 'to_household',
            'created_by', 'created_at',
        ]
        read_only_fields = ['id', 'created_by', 'created_at']

    def validate(self, attrs):
        group = attrs.get('group', getattr(self.instance, 'group', None))
        from_member = attrs.get('from_member', getattr(self.instance, 'from_member', None))
        to_member = attrs.get('to_member', getattr(self.instance, 'to_member', None))
        from_household = attrs.get('from_household', getattr(self.instance, 'from_household', None))
        to_household = attrs.get('to_household', getattr(self.instance, 'to_household', None))

        if group.group_type == Group.GroupType.FAMILY:
            if not from_household or not to_household:
                raise serializers.ValidationError("در گروه خانوادگی، خانوار مبدأ و مقصد الزامی هستند.")
            if from_household.id == to_household.id:
                raise serializers.ValidationError("خانوار مبدأ و مقصد نمی‌توانند یکسان باشند.")
            if from_household.group_id != group.id or to_household.group_id != group.id:
                raise serializers.ValidationError("خانوارهای مبدأ و مقصد باید متعلق به همین گروه باشند.")
            if from_member or to_member:
                raise serializers.ValidationError("در گروه خانوادگی تسویه فقط بین خانوارها ثبت می‌شود.")
        else:
            if not from_member or not to_member:
                raise serializers.ValidationError("در گروه عادی، عضو مبدأ و مقصد الزامی هستند.")
            if from_member.id == to_member.id:
                raise serializers.ValidationError("عضو مبدأ و مقصد نمی‌توانند یکسان باشند.")
            if from_member.group_id != group.id or to_member.group_id != group.id:
                raise serializers.ValidationError("اعضای مبدأ و مقصد باید متعلق به همین گروه باشند.")
            if from_household or to_household:
                raise serializers.ValidationError("در گروه عادی تسویه فقط بین اعضا ثبت می‌شود.")

        return attrs