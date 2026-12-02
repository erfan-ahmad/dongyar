from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import (
    groups_page,
    dashboard_page,
    expenses_page,
    members_page,
    settlements_page,
    quick_register,
    quick_login,
    GroupViewSet,
    HouseholdViewSet,
    MemberViewSet,
    MembershipPeriodViewSet,
    ExpenseViewSet,
    SettlementPaymentViewSet,
)

router = DefaultRouter()
router.register('groups', GroupViewSet, basename='group')
router.register('households', HouseholdViewSet, basename='household')
router.register('members', MemberViewSet, basename='member')
router.register('periods', MembershipPeriodViewSet, basename='period')
router.register('expenses', ExpenseViewSet, basename='expense')
router.register('settlements', SettlementPaymentViewSet, basename='settlement')

urlpatterns = [
    # صفحات فرانت‌اند
    path('', groups_page, name='groups-page'),
    path('g/<int:group_id>/dashboard/', dashboard_page, name='dashboard-page'),
    path('g/<int:group_id>/expenses/', expenses_page, name='expenses-page'),
    path('g/<int:group_id>/members/', members_page, name='members-page'),
    path('g/<int:group_id>/settlements/', settlements_page, name='settlements-page'),

    # مسیرهای API
    path('api/register/', quick_register, name='quick-register'),
    path('api/login/', quick_login, name='quick-login'),
    path('api/', include(router.urls)),
]