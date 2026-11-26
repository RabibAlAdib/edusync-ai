import csv
import tempfile
from pathlib import Path

from django.core.management.base import CommandError
from django.test import SimpleTestCase

from .management.commands.import_university_workbook import (
    CSV_SHEET_FILES,
    DUPLICATE_COURSE_CSV_FILE,
    NOTES_CSV_FILE,
    SHEET_COLUMNS,
    Command,
)


class UniversityDatasetCsvReaderTests(SimpleTestCase):
    def _write_csv(self, path, headers, rows):
        with path.open("w", encoding="utf-8", newline="") as destination:
            writer = csv.DictWriter(destination, fieldnames=headers)
            writer.writeheader()
            writer.writerows(rows)

    def _make_export_directory(self, directory, duplicate_course_name="Example course"):
        course_headers = SHEET_COLUMNS["Course Info"]
        course_row = {header: "" for header in course_headers}
        course_row.update(
            School_Title="Example School",
            Course_Id="EX101",
            Course_Name="Example course",
        )
        self._write_csv(
            directory / CSV_SHEET_FILES["Course Info"],
            course_headers,
            [course_row],
        )

        duplicate_row = dict(course_row, Course_Name=duplicate_course_name)
        self._write_csv(
            directory / DUPLICATE_COURSE_CSV_FILE,
            course_headers,
            [duplicate_row],
        )

        for sheet_name, headers in SHEET_COLUMNS.items():
            if sheet_name == "Course Info":
                continue
            rows = []
            if sheet_name == "Student Info":
                student_row = {header: "" for header in headers}
                student_row.update(Student_Id="S001", CGPA="")
                rows.append(student_row)
            self._write_csv(directory / CSV_SHEET_FILES[sheet_name], headers, rows)

        with (directory / NOTES_CSV_FILE).open("w", encoding="utf-8", newline="") as destination:
            csv.writer(destination).writerows([["Dataset note", "Imported from CSV"]])

    def test_reads_all_csv_sheets_and_normalizes_empty_cells(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            self._make_export_directory(directory, duplicate_course_name="Example course")

            rows = Command()._read_csv_exports(directory)

        self.assertEqual(set(rows), set(SHEET_COLUMNS) | {"Notes"})
        self.assertEqual(rows["Course Info"][0][1]["Course_Id"], "EX101")
        self.assertIsNone(rows["Student Info"][0][1]["CGPA"])
        self.assertEqual(rows["Notes"][0][1]["Label"], "Dataset note")

    def test_rejects_different_duplicate_course_csv(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            self._make_export_directory(directory, duplicate_course_name="Different course")

            with self.assertRaisesMessage(CommandError, "Course Info CSV exports"):
                Command()._read_csv_exports(directory)
