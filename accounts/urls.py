from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.RoleLoginView.as_view(), name="login"),
    path("logout/", views.logout_view, name="logout"),
    # Admin — Users & Department Management (#70). Replaces the Week 2
    # ADMIN_NAV placeholder that pointed straight at django-admin.
    path("admin/users/", views.AdminUserListView.as_view(), name="admin_user_list"),
    path("admin/users/add/", views.AdminUserCreateView.as_view(), name="admin_user_create"),
    path(
        "admin/departments/add/",
        views.AdminDepartmentCreateView.as_view(),
        name="admin_department_create",
    ),
]
