import csv
import ast
import os
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from openpyxl import load_workbook

from accounts.models import Department
from courses.models import CourseCatalogEntry, CourseDepartment, CourseSchool
from university_data.models import (
    FacultyCourseAssignment,
    SectionStudentAssignment,
    StudentCompletedCourse,
    UniversityAcademicCalendarEvent,
    UniversityClassSession,
    UniversityDatasetNote,
    UniversityDepartment,
    UniversityElectivePoolEntry,
    UniversityFaculty,
    UniversityOffering,
    UniversityProgram,
    UniversityProgramPlanEntry,
    UniversityRoom,
    UniversityScheduleTiming,
    UniversitySection,
    UniversityStudent,
    UniversityStudentEnrollment,
)


SHEET_COLUMNS = {
    "Course Info": (
        "School_Title",
        "Course_Id",
        "Cooffered_With",
        "Credit_Hour",
        "Course_Name",
        "Prerequisite_Course",
        "Credit",
        "Dept_Code",
    ),
    "Faculty Info": (
        "Id",
        "School",
        "Name",
        "Designation",
        "Courses_Assigned",
        "RoomNo",
        "Email",
        "Dept_Code",
        "Origin",
    ),
    "Room Info": ("BuildingNo", "FloorNo", "Room_No", "Room_Type", "Capacity", "Origin"),
    "Schedule Timing": (
        "Date",
        "Time",
        "Day",
        "Offered_Course_Id",
        "Course_Id",
        "Assign_Faculty",
        "Section",
        "Total_Student",
        "Room_No",
        "End_Time",
        "Slot",
        "Weekdays",
    ),
    "Enrollment Info": (
        "Offered_Course_Id",
        "Section",
        "Course_Name",
        "Course_Id",
        "Assign_Faculty",
        "Room_No",
        "Course_Type",
        "Credit",
        "Student_Count",
        "Assigned_Sod",
        "Section_Capacity",
        "Seats_Available",
    ),
    "Student Info": (
        "Student_Id",
        "Name",
        "Department",
        "School",
        "Completed_Credit",
        "Completed_Courses",
        "Joining_Date",
        "Advisor_Faculty",
        "CGPA",
        "Semester_Count",
        "Year",
        "Current_Semester",
        "Program_Code",
        "Current_Term",
        "Current_Credit",
        "Admission_Term",
    ),
    "Department Info": ("Dept_Code", "Dept_Name", "School_Code"),
    "Program Info": (
        "Program_Code",
        "Program_Name",
        "Dept_Code",
        "School_Code",
        "Cohorts",
        "Students",
        "Plan_Semesters",
        "Plan_Credits",
    ),
    "Offered Course Info": (
        "Offered_Course_Id",
        "Course_Id",
        "Year",
        "Semester_No",
        "Semester_Name",
        "Term",
        "Section_Count",
        "Total_Enrolled",
    ),
    "Student Enrollment": (
        "Student_Id",
        "Offered_Course_Id",
        "Course_Id",
        "Section",
        "Day",
        "Slot",
        "Time",
        "End_Time",
        "Room_No",
        "Assign_Faculty",
    ),
    "Class Sessions": (
        "Offered_Course_Id",
        "Section",
        "Session_No",
        "Date",
        "Weekday",
        "Slot",
        "Start_Time",
        "End_Time",
        "Room_No",
        "Assign_Faculty",
        "Status",
    ),
    "Academic Calendar": ("Event", "Start_Date", "End_Date", "Status", "Source_Note"),
    "Program Plan": ("Program_Code", "Semester_No", "Course_Id", "Slot_Type", "Credit"),
    "Elective Pools": ("Pool", "Course_Id"),
}

CSV_SHEET_FILES = {
    sheet_name: f"Untitled spreadsheet - {sheet_name}.csv"
    for sheet_name in SHEET_COLUMNS
}
NOTES_CSV_FILE = "Untitled spreadsheet - Notes.csv"
DUPLICATE_COURSE_CSV_FILE = "University_Dataset_FINAL - Course Info.csv"

SHEET_MODELS = (
    ("Course Info", CourseCatalogEntry),
    ("Faculty Info", UniversityFaculty),
    ("Room Info", UniversityRoom),
    ("Schedule Timing", UniversityScheduleTiming),
    ("Enrollment Info", UniversitySection),
    ("Student Info", UniversityStudent),
    ("Department Info", UniversityDepartment),
    ("Program Info", UniversityProgram),
    ("Offered Course Info", UniversityOffering),
    ("Student Enrollment", UniversityStudentEnrollment),
    ("Class Sessions", UniversityClassSession),
    ("Academic Calendar", UniversityAcademicCalendarEvent),
    ("Program Plan", UniversityProgramPlanEntry),
    ("Elective Pools", UniversityElectivePoolEntry),
    ("Notes", UniversityDatasetNote),
)


def _text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    return str(value).strip()


def _integer(value, field, row_number):
    if value is None or isinstance(value, bool):
        raise CommandError(f"Row {row_number}: {field} must be an integer.")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise CommandError(f"Row {row_number}: {field} must be an integer.") from exc
    if number < 0:
        raise CommandError(f"Row {row_number}: {field} cannot be negative.")
    return number


def _decimal(value, field, row_number):
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except Exception as exc:
        raise CommandError(f"Row {row_number}: {field} must be numeric.") from exc


def _date(value, field, row_number):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is not None:
        try:
            return date.fromisoformat(str(value))
        except ValueError:
            pass
    raise CommandError(f"Row {row_number}: {field} must be a date.")


def _time(value, field, row_number):
    if isinstance(value, datetime):
        return value.time().replace(tzinfo=None)
    if isinstance(value, time):
        return value.replace(tzinfo=None)
    if value is not None:
        try:
            return time.fromisoformat(str(value))
        except ValueError:
            pass
    raise CommandError(f"Row {row_number}: {field} must be a time.")


def _list(value, field, row_number):
    if isinstance(value, list):
        result = value
    else:
        try:
            result = ast.literal_eval(_text(value))
        except (ValueError, SyntaxError) as exc:
            raise CommandError(f"Row {row_number}: {field} must contain a valid list.") from exc
    if not isinstance(result, list) or any(item is None for item in result):
        raise CommandError(f"Row {row_number}: {field} must contain a list.")
    normalized = [_text(item) for item in result]
    if len(normalized) != len(set(normalized)):
        raise CommandError(f"Row {row_number}: {field} contains duplicate values.")
    return normalized


def _upsert(model, objects, unique_fields, update_fields, batch_size=1000):
    if objects:
        model.objects.bulk_create(
            objects,
            batch_size=batch_size,
            update_conflicts=True,
            unique_fields=unique_fields,
            update_fields=update_fields,
        )


class Command(BaseCommand):
    help = "Import the university workbook or its CSV exports and create student/faculty accounts."

    def add_arguments(self, parser):
        source = parser.add_mutually_exclusive_group()
        source.add_argument(
            "--file",
            type=Path,
            default=Path(settings.BASE_DIR) / "Dataset" / "University_Dataset_FINAL.xlsx",
            help="Workbook to import.",
        )
        source.add_argument(
            "--csv-dir",
            type=Path,
            help="Directory containing all exported university sheet CSV files.",
        )
        parser.add_argument(
            "--initial-password",
            default=os.environ.get("UNIVERSITY_DATASET_INITIAL_PASSWORD"),
            help="Initial password for newly created student/faculty accounts; never logged.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate every sheet and relationship without writing to the database.",
        )

    def handle(self, *args, **options):
        if options["csv_dir"]:
            source = options["csv_dir"]
            rows = self._read_csv_exports(source)
        else:
            source = options["file"]
            rows = self._read_workbook(source)
        self._validate_workbook(rows)
        if options["dry_run"]:
            self.stdout.write(
                self.style.SUCCESS(f"Dataset validation passed for {source}; no database rows were changed.")
            )
            for sheet_name, data_rows in rows.items():
                self.stdout.write(f"  {sheet_name}: {len(data_rows)} rows")
            return

        User = get_user_model()
        desired_users = [
            (row["Id"], User.Role.FACULTY, row["Name"], row["Email"], row["Dept_Code"])
            for _, row in rows["Faculty Info"]
        ] + [
            (
                row["Student_Id"],
                User.Role.STUDENT,
                row["Name"],
                "",
                row["Department"],
            )
            for _, row in rows["Student Info"]
        ]
        existing_users = {
            user.username: user
            for user in User.objects.filter(username__in=[item[0] for item in desired_users])
        }
        conflicts = [
            username
            for username, role, _, _, _ in desired_users
            if username in existing_users and existing_users[username].role != role
        ]
        if conflicts:
            raise CommandError("A workbook ID is already used by an account with a different role.")

        new_users = [item for item in desired_users if item[0] not in existing_users]
        initial_password = options["initial_password"]
        if new_users and not initial_password:
            raise CommandError(
                "Set UNIVERSITY_DATASET_INITIAL_PASSWORD or pass --initial-password to create accounts."
            )
        if new_users:
            self.stdout.write(
                f"Hashing the shared initial password once for {len(new_users)} new accounts."
            )
            encoded_password = make_password(initial_password)

        with transaction.atomic():
            self._import_schools(rows)
            self._import_course_catalog(rows)
            self._import_departments(rows)
            self._import_programs(rows)
            self._import_rooms(rows)
            school_map = {school.title: school for school in CourseSchool.objects.all()}
            department_map = {dept.code: dept for dept in UniversityDepartment.objects.all()}
            account_department_map = {dept.code: dept for dept in Department.objects.all()}
            course_map = {
                course.course_id: course
                for course in CourseCatalogEntry.objects.all()
            }

            users = []
            for username, role, name, email, department_code in new_users:
                user = User(
                    username=username,
                    first_name=name,
                    email=email,
                    role=role,
                    department=account_department_map[department_code],
                )
                user.password = encoded_password
                users.append(user)
            if users:
                User.objects.bulk_create(users, batch_size=500)

            existing_user_updates = []
            for username, role, name, email, department_code in desired_users:
                user = existing_users.get(username)
                if user is None:
                    continue
                changed = False
                if user.first_name != name:
                    user.first_name = name
                    changed = True
                if role == User.Role.FACULTY and user.email != email:
                    user.email = email
                    changed = True
                department = account_department_map[department_code]
                if user.department_id != department.pk:
                    user.department = department
                    changed = True
                if changed:
                    existing_user_updates.append(user)
            if existing_user_updates:
                User.objects.bulk_update(
                    existing_user_updates,
                    ["first_name", "email", "department"],
                    batch_size=500,
                )

            user_map = {
                user.username: user
                for user in User.objects.filter(username__in=[item[0] for item in desired_users])
            }
            faculty_map = self._import_faculty(rows, school_map, department_map, course_map, user_map)
            student_map = self._import_students(
                rows, school_map, department_map, course_map, faculty_map, user_map
            )
            offering_map = self._import_offerings(rows, course_map)
            room_map = {room.room_no: room for room in UniversityRoom.objects.all()}
            self._import_sections(rows, offering_map, course_map, faculty_map, student_map, room_map)
            self._import_schedules(rows, offering_map, course_map, faculty_map, room_map)
            self._import_student_enrollments(
                rows, student_map, offering_map, course_map, faculty_map, room_map
            )
            self._import_class_sessions(rows, offering_map, faculty_map, room_map)
            self._import_academic_calendar(rows)
            self._import_program_plans(rows, course_map)
            self._import_elective_pools(rows, course_map)
            self._import_notes(rows)

        self.stdout.write(self.style.SUCCESS("University workbook import completed."))
        for sheet_name, model in SHEET_MODELS:
            if model is not None:
                self.stdout.write(f"  {sheet_name}: {model.objects.count()} records")
        self.stdout.write(f"  Elective Pools: {len(rows['Elective Pools'])} records")
        self.stdout.write(
            f"  Accounts: {User.objects.filter(role=User.Role.STUDENT).count()} students, "
            f"{User.objects.filter(role=User.Role.FACULTY).count()} faculty"
        )
        self.stdout.write(f"  Existing accounts updated: {len(existing_user_updates)}")

    def _read_csv_sheet(self, path, sheet_name, expected_headers):
        if not path.is_file():
            raise CommandError(f"CSV file not found for {sheet_name!r}: {path}")
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            headers = tuple(reader.fieldnames or ())
            if headers != expected_headers:
                raise CommandError(
                    f"Unexpected columns in CSV sheet {sheet_name!r}: {headers!r}"
                )

            rows = []
            for row_number, raw_row in enumerate(reader, start=2):
                if None in raw_row:
                    raise CommandError(f"CSV sheet {sheet_name!r}, row {row_number} has extra values.")
                row = {
                    field: value.strip() if value is not None and value.strip() else None
                    for field, value in raw_row.items()
                }
                if any(value is not None for value in row.values()):
                    rows.append((row_number, row))
        return rows

    def _read_csv_exports(self, directory):
        if not directory.is_dir():
            raise CommandError(f"CSV export directory not found: {directory}")

        result = {
            sheet_name: self._read_csv_sheet(
                directory / CSV_SHEET_FILES[sheet_name],
                sheet_name,
                expected_headers,
            )
            for sheet_name, expected_headers in SHEET_COLUMNS.items()
        }

        duplicate_course_rows = self._read_csv_sheet(
            directory / DUPLICATE_COURSE_CSV_FILE,
            "Course Info duplicate",
            SHEET_COLUMNS["Course Info"],
        )
        course_headers = SHEET_COLUMNS["Course Info"]

        def course_row_key(row):
            return tuple(row[field] or "" for field in course_headers)

        if sorted(course_row_key(row) for _, row in duplicate_course_rows) != sorted(
            course_row_key(row) for _, row in result["Course Info"]
        ):
            raise CommandError("The two Course Info CSV exports do not contain the same rows.")

        notes_path = directory / NOTES_CSV_FILE
        if not notes_path.is_file():
            raise CommandError(f"CSV file not found for 'Notes': {notes_path}")
        notes = []
        with notes_path.open(encoding="utf-8-sig", newline="") as source:
            for row_number, values in enumerate(csv.reader(source), start=1):
                if len(values) > 2 and any(value.strip() for value in values[2:]):
                    raise CommandError(f"CSV sheet 'Notes', row {row_number} has extra values.")
                label = values[0].strip() if values and values[0].strip() else None
                value = values[1].strip() if len(values) > 1 and values[1].strip() else None
                if label is not None or value is not None:
                    notes.append((row_number, {"Label": label, "Value": value}))
        result["Notes"] = notes
        return result

    def _read_workbook(self, path):
        if not path.is_file():
            raise CommandError(f"Workbook not found: {path}")
        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except Exception as exc:
            raise CommandError(f"Unable to read Excel workbook {path}.") from exc

        required_sheets = set(SHEET_COLUMNS) | {"Notes"}
        missing_sheets = required_sheets - set(workbook.sheetnames)
        if missing_sheets:
            raise CommandError(f"Workbook is missing sheets: {', '.join(sorted(missing_sheets))}.")

        result = {}
        for sheet_name, expected_headers in SHEET_COLUMNS.items():
            worksheet = workbook[sheet_name]
            iterator = worksheet.iter_rows(values_only=True)
            actual_headers = next(iterator, None)
            if actual_headers is None:
                raise CommandError(f"Sheet {sheet_name!r} is empty.")
            actual_headers = list(actual_headers)
            while actual_headers and actual_headers[-1] is None:
                actual_headers.pop()
            headers = tuple(_text(value) for value in actual_headers)
            if headers != expected_headers:
                raise CommandError(f"Unexpected columns in sheet {sheet_name!r}: {headers!r}")

            data_rows = []
            for row_number, values in enumerate(iterator, start=2):
                values = list(values)
                if len(values) > len(headers) and any(value is not None for value in values[len(headers) :]):
                    raise CommandError(f"Sheet {sheet_name!r}, row {row_number} has extra values.")
                row = {header: values[index] if index < len(values) else None for index, header in enumerate(headers)}
                if any(value is not None and _text(value) for value in row.values()):
                    data_rows.append((row_number, row))
            result[sheet_name] = data_rows

        note_rows = []
        for row_number, values in enumerate(workbook["Notes"].iter_rows(values_only=True), start=1):
            values = list(values)
            label = values[0] if values else None
            value = values[1] if len(values) > 1 else None
            if label is not None or value is not None:
                note_rows.append((row_number, {"Label": label, "Value": value}))
        result["Notes"] = note_rows
        workbook.close()
        return result

    def _validate_workbook(self, rows):
        nullable_fields = {
            ("Student Info", "CGPA"),
            ("Program Plan", "Course_Id"),
            ("Academic Calendar", "Source_Note"),
        }
        for sheet_name, columns in SHEET_COLUMNS.items():
            for row_number, row in rows[sheet_name]:
                for column in columns:
                    value = row[column]
                    if (sheet_name, column) not in nullable_fields and (
                        value is None or not _text(value)
                    ):
                        raise CommandError(
                            f"Sheet {sheet_name!r}, row {row_number}: {column} is required."
                        )

        for sheet_name, key in (
            ("Course Info", "Course_Id"),
            ("Faculty Info", "Id"),
            ("Room Info", "Room_No"),
            ("Student Info", "Student_Id"),
            ("Department Info", "Dept_Code"),
            ("Program Info", "Program_Code"),
            ("Offered Course Info", "Offered_Course_Id"),
        ):
            seen = set()
            for row_number, row in rows[sheet_name]:
                value = _text(row[key])
                if not value:
                    raise CommandError(f"Sheet {sheet_name!r}, row {row_number}: {key} is required.")
                if value in seen:
                    raise CommandError(f"Sheet {sheet_name!r} has a duplicate {key}.")
                seen.add(value)

        for sheet_name, key_fields in (
            ("Schedule Timing", ("Offered_Course_Id", "Section")),
            ("Enrollment Info", ("Offered_Course_Id", "Section")),
            ("Student Enrollment", ("Student_Id", "Offered_Course_Id")),
            ("Class Sessions", ("Offered_Course_Id", "Section", "Session_No")),
        ):
            seen = set()
            for row_number, row in rows[sheet_name]:
                key = tuple(_text(row[field]) for field in key_fields)
                if any(not value for value in key):
                    raise CommandError(f"Sheet {sheet_name!r}, row {row_number}: key values are required.")
                if key in seen:
                    raise CommandError(f"Sheet {sheet_name!r} has a duplicate key {key!r}.")
                seen.add(key)

        courses = {_text(row["Course_Id"]): row for _, row in rows["Course Info"]}
        faculty = {_text(row["Id"]): row for _, row in rows["Faculty Info"]}
        rooms = {_text(row["Room_No"]): row for _, row in rows["Room Info"]}
        students = {_text(row["Student_Id"]): row for _, row in rows["Student Info"]}
        departments = {_text(row["Dept_Code"]): row for _, row in rows["Department Info"]}
        programs = {_text(row["Program_Code"]): row for _, row in rows["Program Info"]}
        offerings = {_text(row["Offered_Course_Id"]): row for _, row in rows["Offered Course Info"]}
        sections = {
            (_text(row["Offered_Course_Id"]), _text(row["Section"])): row
            for _, row in rows["Enrollment Info"]
        }

        def require_reference(sheet, row_number, label, value, valid):
            if value not in valid:
                raise CommandError(
                    f"Sheet {sheet!r}, row {row_number}: {label} references a missing workbook record."
                )

        for row_number, row in rows["Department Info"]:
            require_reference(
                "Department Info",
                row_number,
                "School_Code",
                _text(row["School_Code"]),
                {_text(record["School_Title"]) for _, record in rows["Course Info"]},
            )
        for row_number, row in rows["Faculty Info"]:
            require_reference("Faculty Info", row_number, "Dept_Code", _text(row["Dept_Code"]), departments)
            require_reference(
                "Faculty Info",
                row_number,
                "School",
                _text(row["School"]),
                {_text(record["School_Title"]) for _, record in rows["Course Info"]},
            )
            for course_id in _list(row["Courses_Assigned"], "Courses_Assigned", row_number):
                require_reference("Faculty Info", row_number, "Courses_Assigned", course_id, courses)
        faculty_school_mismatches = [
            row_number
            for row_number, row in rows["Faculty Info"]
            if _text(departments[_text(row["Dept_Code"])]["School_Code"]) != _text(row["School"])
        ]
        if faculty_school_mismatches:
            self.stdout.write(
                self.style.WARNING(
                    "Faculty Info has "
                    f"{len(faculty_school_mismatches)} rows whose School differs from Department Info; "
                    "both workbook values will be retained."
                )
            )
        for row_number, row in rows["Program Info"]:
            require_reference("Program Info", row_number, "Dept_Code", _text(row["Dept_Code"]), departments)
            require_reference(
                "Program Info",
                row_number,
                "School_Code",
                _text(row["School_Code"]),
                {_text(record["School_Title"]) for _, record in rows["Course Info"]},
            )
            if _text(departments[_text(row["Dept_Code"])]["School_Code"]) != _text(row["School_Code"]):
                raise CommandError(f"Program Info row {row_number}: school and department do not match.")
        for row_number, row in rows["Student Info"]:
            require_reference("Student Info", row_number, "Department", _text(row["Department"]), departments)
            require_reference(
                "Student Info", row_number, "School", _text(row["School"]), {_text(r["School_Code"]) for _, r in rows["Department Info"]}
            )
            require_reference("Student Info", row_number, "Program_Code", _text(row["Program_Code"]), programs)
            require_reference(
                "Student Info", row_number, "Advisor_Faculty", _text(row["Advisor_Faculty"]), faculty
            )
            if _text(departments[_text(row["Department"])]["School_Code"]) != _text(row["School"]):
                raise CommandError(f"Student Info row {row_number}: school and department do not match.")
            completed = _list(row["Completed_Courses"], "Completed_Courses", row_number)
            computed_credit = 0
            for course_id in completed:
                require_reference("Student Info", row_number, "Completed_Courses", course_id, courses)
                computed_credit += _integer(courses[course_id]["Credit"], "Credit", row_number)
            if computed_credit != _integer(row["Completed_Credit"], "Completed_Credit", row_number):
                raise CommandError(
                    f"Student Info row {row_number}: Completed_Credit differs from its course-credit total."
                )
            _list(row["Current_Semester"], "Current_Semester", row_number)

        for row_number, row in rows["Offered Course Info"]:
            require_reference(
                "Offered Course Info", row_number, "Course_Id", _text(row["Course_Id"]), courses
            )
        for row_number, row in rows["Program Plan"]:
            require_reference(
                "Program Plan", row_number, "Program_Code", _text(row["Program_Code"]), programs
            )
            if row["Course_Id"] is not None and _text(row["Course_Id"]):
                require_reference("Program Plan", row_number, "Course_Id", _text(row["Course_Id"]), courses)
        for row_number, row in rows["Elective Pools"]:
            require_reference("Elective Pools", row_number, "Course_Id", _text(row["Course_Id"]), courses)

        section_keys = set(sections)
        schedule_keys = {
            (_text(row["Offered_Course_Id"]), _text(row["Section"]))
            for _, row in rows["Schedule Timing"]
        }
        if section_keys != schedule_keys:
            raise CommandError("Schedule Timing and Enrollment Info section keys do not match.")

        for sheet_name in ("Schedule Timing", "Enrollment Info", "Student Enrollment", "Class Sessions"):
            for row_number, row in rows[sheet_name]:
                require_reference(
                    sheet_name, row_number, "Offered_Course_Id", _text(row["Offered_Course_Id"]), offerings
                )
                if sheet_name != "Class Sessions":
                    require_reference(sheet_name, row_number, "Course_Id", _text(row["Course_Id"]), courses)
                require_reference(
                    sheet_name, row_number, "Assign_Faculty", _text(row["Assign_Faculty"]), faculty
                )
                require_reference(sheet_name, row_number, "Room_No", _text(row["Room_No"]), rooms)
                key = (_text(row["Offered_Course_Id"]), _text(row["Section"]))
                require_reference(sheet_name, row_number, "Section", key, section_keys)

        assigned_by_section = {}
        for row_number, row in rows["Enrollment Info"]:
            key = (_text(row["Offered_Course_Id"]), _text(row["Section"]))
            assigned = _list(row["Assigned_Sod"], "Assigned_Sod", row_number)
            if len(assigned) != _integer(row["Student_Count"], "Student_Count", row_number):
                raise CommandError(f"Enrollment Info row {row_number}: Assigned_Sod count is inconsistent.")
            for student_id in assigned:
                require_reference("Enrollment Info", row_number, "Assigned_Sod", student_id, students)
            assigned_by_section[key] = set(assigned)

        enrolled_by_section = {}
        for row_number, row in rows["Student Enrollment"]:
            student_id = _text(row["Student_Id"])
            require_reference("Student Enrollment", row_number, "Student_Id", student_id, students)
            key = (_text(row["Offered_Course_Id"]), _text(row["Section"]))
            require_reference("Student Enrollment", row_number, "Section", key, section_keys)
            section = sections[key]
            for column in ("Course_Id", "Assign_Faculty", "Room_No"):
                if _text(row[column]) != _text(section[column]):
                    raise CommandError(
                        f"Student Enrollment row {row_number}: {column} differs from its section."
                    )
            enrolled_by_section.setdefault(key, set()).add(student_id)
        if assigned_by_section != enrolled_by_section:
            raise CommandError("Enrollment Info assigned students differ from Student Enrollment rows.")

    def _import_schools(self, rows):
        titles = set()
        for sheet_name, field in (
            ("Course Info", "School_Title"),
            ("Faculty Info", "School"),
            ("Student Info", "School"),
            ("Department Info", "School_Code"),
            ("Program Info", "School_Code"),
        ):
            titles.update(_text(row[field]) for _, row in rows[sheet_name])
        CourseSchool.objects.bulk_create(
            [CourseSchool(title=title) for title in titles],
            ignore_conflicts=True,
        )

    def _import_course_catalog(self, rows):
        course_schools = {
            school.title: school
            for school in CourseSchool.objects.filter(
                title__in={_text(row["School_Title"]) for _, row in rows["Course Info"]}
            )
        }
        keys = {
            (_text(row["School_Title"]), _text(row["Dept_Code"]))
            for _, row in rows["Course Info"]
        }
        CourseDepartment.objects.bulk_create(
            [
                CourseDepartment(school=course_schools[school_title], code=code)
                for school_title, code in keys
            ],
            ignore_conflicts=True,
        )
        departments = {
            (department.school.title, department.code): department
            for department in CourseDepartment.objects.filter(
                school__title__in={key[0] for key in keys}
            ).select_related("school")
        }
        objects = []
        for row_number, row in rows["Course Info"]:
            objects.append(
                CourseCatalogEntry(
                    department=departments[(_text(row["School_Title"]), _text(row["Dept_Code"]))],
                    course_id=_text(row["Course_Id"]),
                    cooffered_with=_text(row["Cooffered_With"]),
                    credit_hour=_integer(row["Credit_Hour"], "Credit_Hour", row_number),
                    course_name=_text(row["Course_Name"]),
                    prerequisite_course=_text(row["Prerequisite_Course"]),
                    credit=_integer(row["Credit"], "Credit", row_number),
                )
            )
        _upsert(
            CourseCatalogEntry,
            objects,
            ["course_id"],
            ["department", "cooffered_with", "credit_hour", "course_name", "prerequisite_course", "credit"],
        )

    def _import_departments(self, rows):
        schools = {school.title: school for school in CourseSchool.objects.all()}
        objects = [
            UniversityDepartment(
                code=_text(row["Dept_Code"]),
                name=_text(row["Dept_Name"]),
                school=schools[_text(row["School_Code"])],
            )
            for _, row in rows["Department Info"]
        ]
        _upsert(UniversityDepartment, objects, ["code"], ["name", "school"])
        Department.objects.bulk_create(
            [
                Department(code=department.code, name=department.name)
                for department in objects
            ],
            ignore_conflicts=True,
        )

    def _import_programs(self, rows):
        schools = {school.title: school for school in CourseSchool.objects.all()}
        departments = {department.code: department for department in UniversityDepartment.objects.all()}
        objects = []
        for row_number, row in rows["Program Info"]:
            objects.append(
                UniversityProgram(
                    program_code=_text(row["Program_Code"]),
                    name=_text(row["Program_Name"]),
                    department=departments[_text(row["Dept_Code"])],
                    school=schools[_text(row["School_Code"])],
                    cohorts=_integer(row["Cohorts"], "Cohorts", row_number),
                    student_count=_integer(row["Students"], "Students", row_number),
                    plan_semesters=_integer(row["Plan_Semesters"], "Plan_Semesters", row_number),
                    plan_credits=_integer(row["Plan_Credits"], "Plan_Credits", row_number),
                )
            )
        _upsert(
            UniversityProgram,
            objects,
            ["program_code"],
            ["name", "department", "school", "cohorts", "student_count", "plan_semesters", "plan_credits"],
        )

    def _import_rooms(self, rows):
        objects = [
            UniversityRoom(
                room_no=_text(row["Room_No"]),
                building_no=_text(row["BuildingNo"]),
                floor_no=_integer(row["FloorNo"], "FloorNo", row_number),
                room_type=_text(row["Room_Type"]),
                capacity=_integer(row["Capacity"], "Capacity", row_number),
                origin=_text(row["Origin"]),
            )
            for row_number, row in rows["Room Info"]
        ]
        _upsert(
            UniversityRoom,
            objects,
            ["room_no"],
            ["building_no", "floor_no", "room_type", "capacity", "origin"],
        )

    def _import_faculty(self, rows, schools, departments, courses, users):
        faculty_objects = []
        assignments = []
        for row_number, row in rows["Faculty Info"]:
            faculty_id = _text(row["Id"])
            faculty_objects.append(
                UniversityFaculty(
                    faculty_id=faculty_id,
                    user=users[faculty_id],
                    school=schools[_text(row["School"])],
                    name=_text(row["Name"]),
                    designation=_text(row["Designation"]),
                    room_no=_text(row["RoomNo"]),
                    email=_text(row["Email"]),
                    department=departments[_text(row["Dept_Code"])],
                    origin=_text(row["Origin"]),
                )
            )
            for position, course_id in enumerate(
                _list(row["Courses_Assigned"], "Courses_Assigned", row_number), start=1
            ):
                assignments.append(
                    FacultyCourseAssignment(
                        faculty_id=faculty_id,
                        course_id=courses[course_id].pk,
                        position=position,
                    )
                )
        _upsert(
            UniversityFaculty,
            faculty_objects,
            ["faculty_id"],
            ["user", "school", "name", "designation", "room_no", "email", "department", "origin"],
        )
        FacultyCourseAssignment.objects.all().delete()
        FacultyCourseAssignment.objects.bulk_create(assignments, batch_size=2000)
        return {
            faculty.faculty_id: faculty
            for faculty in UniversityFaculty.objects.all()
        }

    def _import_students(self, rows, schools, departments, courses, faculty, users):
        programs = {program.program_code: program for program in UniversityProgram.objects.all()}
        student_objects = []
        completions = []
        for row_number, row in rows["Student Info"]:
            student_id = _text(row["Student_Id"])
            student_objects.append(
                UniversityStudent(
                    student_id=student_id,
                    user=users[student_id],
                    name=_text(row["Name"]),
                    department=departments[_text(row["Department"])],
                    school=schools[_text(row["School"])],
                    completed_credit=_integer(row["Completed_Credit"], "Completed_Credit", row_number),
                    joining_date=_date(row["Joining_Date"], "Joining_Date", row_number),
                    advisor_faculty=faculty[_text(row["Advisor_Faculty"])],
                    cgpa=_decimal(row["CGPA"], "CGPA", row_number),
                    semester_count=_integer(row["Semester_Count"], "Semester_Count", row_number),
                    year=_integer(row["Year"], "Year", row_number),
                    current_semester=_list(row["Current_Semester"], "Current_Semester", row_number),
                    program=programs[_text(row["Program_Code"])],
                    current_term=_text(row["Current_Term"]),
                    current_credit=_integer(row["Current_Credit"], "Current_Credit", row_number),
                    admission_term=_text(row["Admission_Term"]),
                )
            )
            for position, course_id in enumerate(
                _list(row["Completed_Courses"], "Completed_Courses", row_number), start=1
            ):
                completions.append(
                    StudentCompletedCourse(
                        student_id=student_id,
                        course_id=courses[course_id].pk,
                        position=position,
                    )
                )
        _upsert(
            UniversityStudent,
            student_objects,
            ["student_id"],
            [
                "user",
                "name",
                "department",
                "school",
                "completed_credit",
                "joining_date",
                "advisor_faculty",
                "cgpa",
                "semester_count",
                "year",
                "current_semester",
                "program",
                "current_term",
                "current_credit",
                "admission_term",
            ],
        )
        StudentCompletedCourse.objects.all().delete()
        StudentCompletedCourse.objects.bulk_create(completions, batch_size=2000)
        return {student.student_id: student for student in UniversityStudent.objects.all()}

    def _import_offerings(self, rows, courses):
        objects = []
        for row_number, row in rows["Offered Course Info"]:
            objects.append(
                UniversityOffering(
                    offered_course_id=_text(row["Offered_Course_Id"]),
                    course=courses[_text(row["Course_Id"])],
                    year=_integer(row["Year"], "Year", row_number),
                    semester_no=_integer(row["Semester_No"], "Semester_No", row_number),
                    semester_name=_text(row["Semester_Name"]),
                    term=_text(row["Term"]),
                    section_count=_integer(row["Section_Count"], "Section_Count", row_number),
                    total_enrolled=_integer(row["Total_Enrolled"], "Total_Enrolled", row_number),
                )
            )
        _upsert(
            UniversityOffering,
            objects,
            ["offered_course_id"],
            ["course", "year", "semester_no", "semester_name", "term", "section_count", "total_enrolled"],
        )
        return {offering.offered_course_id: offering for offering in UniversityOffering.objects.all()}

    def _import_sections(self, rows, offerings, courses, faculty, students, rooms):
        objects = []
        for row_number, row in rows["Enrollment Info"]:
            section = UniversitySection(
                offered_course=offerings[_text(row["Offered_Course_Id"])],
                section_no=_integer(row["Section"], "Section", row_number),
                course_name=_text(row["Course_Name"]),
                course=courses[_text(row["Course_Id"])],
                faculty=faculty[_text(row["Assign_Faculty"])],
                room=rooms[_text(row["Room_No"])],
                course_type=_text(row["Course_Type"]),
                credit=_integer(row["Credit"], "Credit", row_number),
                student_count=_integer(row["Student_Count"], "Student_Count", row_number),
                section_capacity=_integer(row["Section_Capacity"], "Section_Capacity", row_number),
                seats_available=_integer(row["Seats_Available"], "Seats_Available", row_number),
            )
            objects.append(section)
        _upsert(
            UniversitySection,
            objects,
            ["offered_course", "section_no"],
            [
                "course_name",
                "course",
                "faculty",
                "room",
                "course_type",
                "credit",
                "student_count",
                "section_capacity",
                "seats_available",
            ],
        )
        sections = {
            (section.offered_course_id, section.section_no): section
            for section in UniversitySection.objects.all()
        }
        assignments = []
        for row_number, row in rows["Enrollment Info"]:
            key = (_text(row["Offered_Course_Id"]), _integer(row["Section"], "Section", row_number))
            for position, student_id in enumerate(
                _list(row["Assigned_Sod"], "Assigned_Sod", row_number), start=1
            ):
                assignments.append(
                    SectionStudentAssignment(
                        section=sections[key],
                        student=students[student_id],
                        position=position,
                    )
                )
        SectionStudentAssignment.objects.all().delete()
        SectionStudentAssignment.objects.bulk_create(assignments, batch_size=2000)
        return sections

    def _import_schedules(self, rows, offerings, courses, faculty, rooms):
        objects = []
        for row_number, row in rows["Schedule Timing"]:
            objects.append(
                UniversityScheduleTiming(
                    offered_course=offerings[_text(row["Offered_Course_Id"])],
                    section_no=_integer(row["Section"], "Section", row_number),
                    date=_date(row["Date"], "Date", row_number),
                    time=_time(row["Time"], "Time", row_number),
                    day=_text(row["Day"]),
                    course=courses[_text(row["Course_Id"])],
                    faculty=faculty[_text(row["Assign_Faculty"])],
                    total_student=_integer(row["Total_Student"], "Total_Student", row_number),
                    room=rooms[_text(row["Room_No"])],
                    end_time=_time(row["End_Time"], "End_Time", row_number),
                    slot=_text(row["Slot"]),
                    weekdays=_text(row["Weekdays"]),
                )
            )
        _upsert(
            UniversityScheduleTiming,
            objects,
            ["offered_course", "section_no"],
            [
                "date",
                "time",
                "day",
                "course",
                "faculty",
                "total_student",
                "room",
                "end_time",
                "slot",
                "weekdays",
            ],
        )

    def _import_student_enrollments(self, rows, students, offerings, courses, faculty, rooms):
        objects = []
        for row_number, row in rows["Student Enrollment"]:
            objects.append(
                UniversityStudentEnrollment(
                    student=students[_text(row["Student_Id"])],
                    offered_course=offerings[_text(row["Offered_Course_Id"])],
                    course=courses[_text(row["Course_Id"])],
                    section_no=_integer(row["Section"], "Section", row_number),
                    day=_text(row["Day"]),
                    slot=_text(row["Slot"]),
                    time=_time(row["Time"], "Time", row_number),
                    end_time=_time(row["End_Time"], "End_Time", row_number),
                    room=rooms[_text(row["Room_No"])],
                    faculty=faculty[_text(row["Assign_Faculty"])],
                )
            )
        _upsert(
            UniversityStudentEnrollment,
            objects,
            ["student", "offered_course"],
            ["course", "section_no", "day", "slot", "time", "end_time", "room", "faculty"],
            batch_size=1000,
        )

    def _import_class_sessions(self, rows, offerings, faculty, rooms):
        objects = []
        for row_number, row in rows["Class Sessions"]:
            objects.append(
                UniversityClassSession(
                    offered_course=offerings[_text(row["Offered_Course_Id"])],
                    section_no=_integer(row["Section"], "Section", row_number),
                    session_no=_integer(row["Session_No"], "Session_No", row_number),
                    date=_date(row["Date"], "Date", row_number),
                    weekday=_text(row["Weekday"]),
                    slot=_text(row["Slot"]),
                    start_time=_time(row["Start_Time"], "Start_Time", row_number),
                    end_time=_time(row["End_Time"], "End_Time", row_number),
                    room=rooms[_text(row["Room_No"])],
                    faculty=faculty[_text(row["Assign_Faculty"])],
                    status=_text(row["Status"]),
                )
            )
        _upsert(
            UniversityClassSession,
            objects,
            ["offered_course", "section_no", "session_no"],
            ["date", "weekday", "slot", "start_time", "end_time", "room", "faculty", "status"],
            batch_size=1000,
        )

    def _import_academic_calendar(self, rows):
        objects = []
        for row_number, row in rows["Academic Calendar"]:
            objects.append(
                UniversityAcademicCalendarEvent(
                    source_row_number=row_number,
                    event=_text(row["Event"]),
                    start_date=_date(row["Start_Date"], "Start_Date", row_number),
                    end_date=_date(row["End_Date"], "End_Date", row_number),
                    status=_text(row["Status"]),
                    source_note=_text(row["Source_Note"]),
                )
            )
        _upsert(
            UniversityAcademicCalendarEvent,
            objects,
            ["source_row_number"],
            ["event", "start_date", "end_date", "status", "source_note"],
        )

    def _import_program_plans(self, rows, courses):
        programs = {program.program_code: program for program in UniversityProgram.objects.all()}
        objects = []
        for row_number, row in rows["Program Plan"]:
            course_id = _text(row["Course_Id"]) or None
            objects.append(
                UniversityProgramPlanEntry(
                    source_row_number=row_number,
                    program=programs[_text(row["Program_Code"])],
                    semester_no=_integer(row["Semester_No"], "Semester_No", row_number),
                    course=courses[course_id] if course_id else None,
                    slot_type=_text(row["Slot_Type"]),
                    credit=_integer(row["Credit"], "Credit", row_number),
                )
            )
        _upsert(
            UniversityProgramPlanEntry,
            objects,
            ["source_row_number"],
            ["program", "semester_no", "course", "slot_type", "credit"],
        )

    def _import_elective_pools(self, rows, courses):
        objects = [
            UniversityElectivePoolEntry(pool=_text(row["Pool"]), course=courses[_text(row["Course_Id"])])
            for _, row in rows["Elective Pools"]
        ]
        UniversityElectivePoolEntry.objects.all().delete()
        if objects:
            UniversityElectivePoolEntry.objects.bulk_create(objects, batch_size=1000)

    def _import_notes(self, rows):
        objects = [
            UniversityDatasetNote(
                row_number=row_number,
                label=_text(row["Label"]),
                value=_text(row["Value"]),
            )
            for row_number, row in rows["Notes"]
        ]
        _upsert(UniversityDatasetNote, objects, ["row_number"], ["label", "value"])
