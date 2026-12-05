from django.urls import path

from . import exam_views, views

app_name = "scheduler"

# "scheduler-admin/..." rather than "admin/..." (even though these are all
# Admin-only screens): this app's urls.py is included at config/urls.py's
# root "", same as courses/ingestion/evaluation, and a literal top-level
# "admin/" segment collides with django.contrib.admin's own reserved
# prefix — its AdminSite registers a catch-all route (admin/<path:url>)
# that intercepts every request under "admin/" before this app's own
# urlpatterns are ever tried, redirecting to django-admin's login instead
# of 404ing and falling through. accounts' own "admin/users/" screen
# avoids this the same way Django itself requires — not by renaming the
# segment, but because accounts.urls is included under "accounts/", so
# its real path is "/accounts/admin/users/", never a literal leading
# "admin/" prefix either.

urlpatterns = [
    # Admin — Buildings & Rooms (#71)
    path(
        "scheduler-admin/buildings/",
        views.AdminBuildingsRoomsView.as_view(),
        name="admin_buildings_rooms",
    ),
    path(
        "scheduler-admin/buildings/rooms/add/",
        views.AdminRoomCreateView.as_view(),
        name="admin_room_create",
    ),
    path(
        "scheduler-admin/buildings/rooms/<int:pk>/edit/",
        views.AdminRoomUpdateView.as_view(),
        name="admin_room_edit",
    ),
    # Admin — Scheduler Setup (#72)
    path(
        "scheduler-admin/scheduler-setup/",
        views.AdminSchedulerSetupView.as_view(),
        name="admin_scheduler_setup",
    ),
    path(
        "scheduler-admin/scheduler-setup/time-slots/add/",
        views.AdminTimeSlotCreateView.as_view(),
        name="admin_time_slot_create",
    ),
    path(
        "scheduler-admin/scheduler-setup/blackouts/add/",
        views.AdminBlackoutPeriodCreateView.as_view(),
        name="admin_blackout_create",
    ),
    path(
        "scheduler-admin/scheduler-setup/datasets/upload/",
        views.AdminHistoricalDatasetUploadView.as_view(),
        name="admin_dataset_upload",
    ),
    # Admin — Scheduling Agent assignment (#73)
    path(
        "scheduler-admin/agent-assignments/",
        views.AdminAgentAssignmentListView.as_view(),
        name="admin_agent_assignments",
    ),
    path(
        "scheduler-admin/agent-assignments/add/",
        views.AdminAgentAssignmentCreateView.as_view(),
        name="admin_agent_assignment_create",
    ),
    path(
        "scheduler-admin/agent-assignments/<int:pk>/deactivate/",
        views.AdminAgentAssignmentDeactivateView.as_view(),
        name="admin_agent_assignment_deactivate",
    ),
    # Faculty — Exam & Routine Constraints Upload (#74)
    path("faculty/constraints/", views.FacultyConstraintListView.as_view(), name="faculty_constraint_list"),
    path(
        "faculty/constraints/add/",
        views.FacultyConstraintCreateView.as_view(),
        name="faculty_constraint_create",
    ),
    path(
        "faculty/room-requests/",
        views.FacultyRoomRequestListView.as_view(),
        name="faculty_room_request_list",
    ),
    path(
        "faculty/room-requests/add/",
        views.FacultyRoomRequestCreateView.as_view(),
        name="faculty_room_request_create",
    ),
    # Scheduling Agent — pre-check queue (#75)
    path("agent/queue/", views.SchedulingAgentQueueView.as_view(), name="agent_queue"),
    path(
        "agent/queue/<int:pk>/approve/",
        views.SchedulingAgentApproveView.as_view(),
        name="agent_approve",
    ),
    path(
        "agent/queue/<int:pk>/return/",
        views.SchedulingAgentReturnView.as_view(),
        name="agent_return",
    ),
    # Admin — Conflict Report & Solver (#76, Week 9)
    path(
        "scheduler-admin/conflicts/",
        views.AdminConflictSolverView.as_view(),
        name="admin_conflict_solver",
    ),
    path(
        "scheduler-admin/conflicts/<int:pk>/resolve/",
        views.AdminConflictResolveView.as_view(),
        name="admin_conflict_resolve",
    ),
    # Admin — Published Schedule (#77, Week 9)
    path(
        "scheduler-admin/published-schedule/",
        views.AdminPublishedScheduleView.as_view(),
        name="admin_published_schedule",
    ),
    # My Schedule — any role, read-only, locked entries only (#78, Week 10)
    path("schedule/", views.MyPublishedScheduleView.as_view(), name="my_schedule"),
    # Exam & Classroom Conflict Resolver: faculty requests, agent review, admin checks
    path(
        "faculty/exam-requests/",
        exam_views.FacultyExamRequestListView.as_view(),
        name="faculty_exam_requests",
    ),
    path(
        "faculty/exam-requests/add/",
        exam_views.FacultyExamRequestCreateView.as_view(),
        name="faculty_exam_request_create",
    ),
    path(
        "faculty/exam-requests/<int:pk>/<str:action>/",
        exam_views.FacultyExamRequestActionView.as_view(),
        name="faculty_exam_request_action",
    ),
    path("agent/exam-requests/", exam_views.AgentExamRequestsView.as_view(), name="agent_exam_requests"),
    path(
        "agent/exam-requests/<int:pk>/approve/",
        exam_views.AgentExamRequestApproveView.as_view(),
        name="agent_exam_approve",
    ),
    path(
        "agent/exam-requests/<int:pk>/return/",
        exam_views.AgentExamRequestReturnView.as_view(),
        name="agent_exam_return",
    ),
    path("scheduler-admin/free-slots/", exam_views.AdminFreeSlotsView.as_view(), name="admin_free_slots"),
    path(
        "scheduler-admin/timetable-check/",
        exam_views.AdminTimetableCheckView.as_view(),
        name="admin_timetable_check",
    ),
]
