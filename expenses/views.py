from django.shortcuts import render
from django.contrib.auth import get_user_model, login
from rest_framework import viewsets, status, mixins
from rest_framework.decorators import action, api_view, permission_classes as perm_classes
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from django.db.models import Q
from django.contrib.auth import get_user_model, login, authenticate

from .models import (
    Group,
    Household,
    Member,
    MembershipPeriod,
    Expense,
    SettlementPayment,
)
from .serializers import (
    GroupSerializer,
    HouseholdSerializer,
    MemberSerializer,
    MembershipPeriodSerializer,
    ExpenseSerializer,
    SettlementPaymentSerializer,
)
from .permissions import IsCreatorOrReadOnly
from .services import calculate_group_financial_report, FinancialCalculationError

User = get_user_model()


def groups_page(request):
    return render(request, 'expenses/groups.html', {'active_page': 'groups'})

def dashboard_page(request, group_id):
    return render(request, 'expenses/dashboard.html', {'active_page': 'dashboard', 'group_id': group_id})

def expenses_page(request, group_id):
    return render(request, 'expenses/expenses.html', {'active_page': 'expenses', 'group_id': group_id})

def members_page(request, group_id):
    return render(request, 'expenses/members.html', {'active_page': 'members', 'group_id': group_id})

def settlements_page(request, group_id):
    return render(request, 'expenses/settlements.html', {'active_page': 'settlements', 'group_id': group_id})

@api_view(['POST'])
@perm_classes([AllowAny])
def quick_register(request):
    """ثبت‌نام سریع + عضویت خودکار در گروه در صورت وارد کردن کد دعوت"""
    username = request.data.get('username', '').strip()
    password = request.data.get('password', '').strip()
    invite_code = request.data.get('invite_code', '').strip().upper()

    if not username or not password:
        return Response({'detail': 'نام کاربری و رمز عبور الزامی است.'}, status=status.HTTP_400_BAD_REQUEST)
    if User.objects.filter(username=username).exists():
        return Response({'detail': 'این نام کاربری قبلاً ثبت شده است.'}, status=status.HTTP_400_BAD_REQUEST)

    group = None
    if invite_code:
        group = Group.objects.filter(invite_code=invite_code).first()
        if not group:
            return Response({'detail': 'گروهی با این کد دعوت پیدا نشد.'}, status=status.HTTP_400_BAD_REQUEST)

    user = User.objects.create_user(username=username, password=password)
    if group:
        group.allowed_users.add(user)

    login(request, user)
    return Response({
        'username': user.username,
        'joined_group_id': group.id if group else None,
    }, status=status.HTTP_201_CREATED)
@api_view(['POST'])
@perm_classes([AllowAny])
def quick_login(request):
    """ورود کاربر با نام کاربری و رمز عبور"""
    username = request.data.get('username', '').strip()
    password = request.data.get('password', '').strip()
    if not username or not password:
        return Response({'detail': 'نام کاربری و رمز عبور الزامی است.'}, status=status.HTTP_400_BAD_REQUEST)
    user = authenticate(request, username=username, password=password)
    if user is None:
        return Response({'detail': 'نام کاربری یا رمز عبور اشتباه است.'}, status=status.HTTP_400_BAD_REQUEST)
    login(request, user)
    return Response({'username': user.username}, status=status.HTTP_200_OK)

class GroupViewSet(viewsets.ModelViewSet):
    serializer_class = GroupSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        return Group.objects.filter(
            Q(created_by=user) | Q(allowed_users=user) | Q(members__user=user)
        ).distinct().order_by('-created_at')

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=False, methods=['post'])
    def join(self, request):
        """عضویت کاربر لاگین‌شده در یک گروه با کد دعوت"""
        code = request.data.get('invite_code', '').strip().upper()
        if not code:
            return Response({'detail': 'کد دعوت الزامی است.'}, status=status.HTTP_400_BAD_REQUEST)
        group = Group.objects.filter(invite_code=code).first()
        if not group:
            return Response({'detail': 'گروهی با این کد دعوت پیدا نشد.'}, status=status.HTTP_404_NOT_FOUND)
        group.allowed_users.add(request.user)
        return Response({'id': group.id, 'name': group.name}, status=status.HTTP_200_OK)
    @action(detail=True, methods=['get'])
    def report(self, request, pk=None):
        """گزارش مالی، تراز اعضا/خانوارها و پیشنهاد تسویه"""
        group = self.get_object()
        try:
            data = calculate_group_financial_report(group)
        except FinancialCalculationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(data, status=status.HTTP_200_OK)
class HouseholdViewSet(viewsets.ModelViewSet):
    serializer_class = HouseholdSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = Household.objects.all()
        group_id = self.request.query_params.get('group')
        if group_id:
            qs = qs.filter(group_id=group_id)
        return qs


class MemberViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    """
    حذف فیزیکی عضو غیرفعال است تا سوابق مالی از بین نروند.
    برای خروج عضو باید روی MembershipPeriod تاریخ پایان (end_date) ثبت شود.
    """
    serializer_class = MemberSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = Member.objects.select_related('household').prefetch_related('periods')
        group_id = self.request.query_params.get('group')
        if group_id:
            qs = qs.filter(group_id=group_id)
        return qs


class MembershipPeriodViewSet(viewsets.ModelViewSet):
    serializer_class = MembershipPeriodSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = MembershipPeriod.objects.select_related('member')
        member_id = self.request.query_params.get('member')
        group_id = self.request.query_params.get('group')
        if member_id:
            qs = qs.filter(member_id=member_id)
        if group_id:
            qs = qs.filter(member__group_id=group_id)
        return qs


class ExpenseViewSet(viewsets.ModelViewSet):
    serializer_class = ExpenseSerializer
    permission_classes = [IsAuthenticated, IsCreatorOrReadOnly]

    def get_queryset(self):
        qs = Expense.objects.prefetch_related(
            'payers__member',
            'beneficiary_households',
            'beneficiary_members',
        )
        group_id = self.request.query_params.get('group')
        if group_id:
            qs = qs.filter(group_id=group_id)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class SettlementPaymentViewSet(viewsets.ModelViewSet):
    serializer_class = SettlementPaymentSerializer
    permission_classes = [IsAuthenticated, IsCreatorOrReadOnly]

    def get_queryset(self):
        qs = SettlementPayment.objects.select_related(
            'from_member', 'to_member', 'from_household', 'to_household'
        )
        group_id = self.request.query_params.get('group')
        if group_id:
            qs = qs.filter(group_id=group_id)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)