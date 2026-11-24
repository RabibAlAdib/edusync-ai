import csv
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from courses.models import CourseCatalogEntry, CourseDepartment, CourseSchool


CSV_COLUMNS = (
    "School_Title",
    "Course_Id",
    "Cooffered_With",
    "Credit_Hour",
    "Course_Name",
    "Prerequisite_Course",
    "Credit",
    "Dept_Code",
)


class Command(BaseCommand):
    help = "Import the university course CSV into the normalized course catalog tables."

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            type=Path,
            default=Path(settings.BASE_DIR) / "Dataset" / "University_Dataset_FINAL - Course Info.csv",
            help="CSV file to import.",
        )

    def handle(self, *args, **options):
        csv_path = options["file"]
        rows = self._read_rows(csv_path)

        school_titles = {row["School_Title"] for row in rows}
        department_keys = {(row["School_Title"], row["Dept_Code"]) for row in rows}
        course_ids = {row["Course_Id"] for row in rows}

        with transaction.atomic():
            CourseSchool.objects.bulk_create(
                [CourseSchool(title=title) for title in school_titles],
                ignore_conflicts=True,
            )
            schools = {
                school.title: school
                for school in CourseSchool.objects.filter(title__in=school_titles)
            }

            departments = {
                (department.school.title, department.code): department
                for department in CourseDepartment.objects.filter(school__title__in=school_titles).select_related(
                    "school"
                )
            }
            missing_departments = department_keys - departments.keys()
            CourseDepartment.objects.bulk_create(
                [
                    CourseDepartment(school=schools[school_title], code=code)
                    for school_title, code in missing_departments
                ],
                ignore_conflicts=True,
            )
            departments = {
                (department.school.title, department.code): department
                for department in CourseDepartment.objects.filter(school__title__in=school_titles).select_related(
                    "school"
                )
            }

            existing_course_ids = set(
                CourseCatalogEntry.objects.filter(course_id__in=course_ids).values_list("course_id", flat=True)
            )
            entries = [
                CourseCatalogEntry(
                    department=departments[(row["School_Title"], row["Dept_Code"])],
                    course_id=row["Course_Id"],
                    cooffered_with=row["Cooffered_With"],
                    credit_hour=row["Credit_Hour"],
                    course_name=row["Course_Name"],
                    prerequisite_course=row["Prerequisite_Course"],
                    credit=row["Credit"],
                )
                for row in rows
            ]
            CourseCatalogEntry.objects.bulk_create(
                entries,
                batch_size=500,
                update_conflicts=True,
                unique_fields=["course_id"],
                update_fields=[
                    "department",
                    "cooffered_with",
                    "credit_hour",
                    "course_name",
                    "prerequisite_course",
                    "credit",
                ],
            )

        created = len(course_ids - existing_course_ids)
        updated = len(existing_course_ids)

        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {len(rows)} rows from {csv_path}: {created} created, {updated} updated."
            )
        )

    def _read_rows(self, csv_path):
        with csv_path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            if reader.fieldnames is None:
                raise CommandError(f"{csv_path} is empty or missing a header row.")
            if len(reader.fieldnames) != len(CSV_COLUMNS) or set(reader.fieldnames) != set(CSV_COLUMNS):
                missing = sorted(set(CSV_COLUMNS) - set(reader.fieldnames))
                extra = sorted(set(reader.fieldnames) - set(CSV_COLUMNS))
                raise CommandError(f"Unexpected CSV columns. Missing: {missing}; extra: {extra}.")

            rows = []
            seen_course_ids = set()
            for line_number, row in enumerate(reader, start=2):
                if None in row:
                    raise CommandError(f"Row {line_number} has more values than the header.")
                for column in CSV_COLUMNS:
                    value = row[column]
                    if value is None or not value.strip():
                        raise CommandError(f"Row {line_number} has an empty {column} value.")

                course_id = row["Course_Id"]
                if course_id in seen_course_ids:
                    raise CommandError(f"Row {line_number} duplicates Course_Id {course_id!r}.")
                seen_course_ids.add(course_id)

                for column in ("Credit_Hour", "Credit"):
                    try:
                        row[column] = int(row[column])
                    except ValueError as exc:
                        raise CommandError(
                            f"Row {line_number} has a non-integer {column} value."
                        ) from exc

                rows.append(row)

        if not rows:
            raise CommandError(f"{csv_path} contains no course rows.")
        return rows
