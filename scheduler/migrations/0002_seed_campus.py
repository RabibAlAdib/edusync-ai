"""
Seeds the 3-building x 9-floor x 150+-room campus (Scheduler Spec §2.1's
layout: Jubilee 56 rooms, DMK 52, BC 50 — 158 total, deliberately above
the "150+" figure so later real additions need no schema change) plus a
10-slot sample exam period, so Week 8's screens have real rows to show
without waiting on the real room list from the Manual Research companion
document (per the Development Implementation Plan's own Week 8
instruction: "seed clearly-labeled synthetic data... do not let a missing
real dataset block this week's build").

THIS DATA IS SYNTHETIC — generated here, not sourced from the actual
campus floor plan. Swapping in the real room list later is a data change
only (delete/replace these rows, or add a real `source` distinction if
ever needed); nothing downstream depends on these exact room numbers or
capacities. `department_affinity` is deliberately left unset on every
seeded room — inventing a department/room pairing without real data to
back it would be a guess dressed up as a fact, which this project's own
design rules (Custom Instruction.md #1) argue against even for seed data.
An Admin can set real affinities later from the Buildings & Rooms screen.
"""

from __future__ import annotations

import datetime

from django.db import migrations

# (floor_number -> room count), summing to each building's spec total.
JUBILEE_FLOORS = [4, 6, 7, 7, 7, 6, 6, 7, 6]  # sum 56; floors 7-9 are CSE/EEE labs
DMK_FLOORS = [4, 5, 6, 6, 6, 6, 6, 6, 7]  # sum 52; floors 1-2 carry a shared lecture hall
BC_FLOORS = [4, 5, 6, 6, 6, 6, 6, 6, 5]  # sum 50; floor 9 carries the dedicated exam hall

EQUIPMENT = {
    "standard_classroom": ["projector"],
    "computer_lab": ["30_pcs", "projector", "ac"],
    "specialized_lab": ["lab_bench", "fume_hood"],
    "lecture_hall": ["pa_system", "projector"],
    "exam_hall": ["pa_system", "cctv"],
}
CAPACITY_RANGE = {
    "standard_classroom": (35, 60),
    "computer_lab": (25, 35),
    "specialized_lab": (20, 30),
    "lecture_hall": (100, 150),
    "exam_hall": (200, 250),
}


def _capacity(room_type: str, seed: int) -> int:
    lo, hi = CAPACITY_RANGE[room_type]
    return lo + (seed * 7) % (hi - lo + 1)


def _seed_building(apps, code: str, name: str, floor_counts: list[int], lab_floors: set[int]):
    Building = apps.get_model("scheduler", "Building")
    Floor = apps.get_model("scheduler", "Floor")
    Room = apps.get_model("scheduler", "Room")

    building = Building.objects.create(code=code, name=name)
    under_maintenance_set = False

    for floor_number, room_count in enumerate(floor_counts, start=1):
        floor = Floor.objects.create(building=building, floor_number=floor_number)

        for seq in range(1, room_count + 1):
            room_number = f"{floor_number}{seq:02d}"

            if floor_number in lab_floors and seq <= 2:
                room_type = "computer_lab"
            elif code == "DMK" and floor_number in (1, 2) and seq == 1:
                room_type = "lecture_hall"
            elif code == "BC" and floor_number == 9 and seq == 1:
                room_type = "exam_hall"
            elif code == "BC" and seq == room_count:
                room_type = "specialized_lab"
            else:
                room_type = "standard_classroom"

            status = "active"
            if code == "DMK" and floor_number == 6 and seq == room_count and not under_maintenance_set:
                status = "under_maintenance"
                under_maintenance_set = True

            Room.objects.create(
                floor=floor,
                room_number=room_number,
                capacity=_capacity(room_type, floor_number * 10 + seq),
                room_type=room_type,
                equipment_flags=EQUIPMENT[room_type],
                status=status,
            )


def seed_campus(apps, schema_editor):
    Building = apps.get_model("scheduler", "Building")
    if Building.objects.exists():
        return  # already seeded (e.g. re-run against an existing dev DB)

    _seed_building(apps, "JUB", "Jubilee", JUBILEE_FLOORS, lab_floors={7, 8, 9})
    _seed_building(apps, "DMK", "DMK", DMK_FLOORS, lab_floors=set())
    _seed_building(apps, "BC", "BC", BC_FLOORS, lab_floors=set())

    TimeSlot = apps.get_model("scheduler", "TimeSlot")
    exam_period = "2026-Fall-Finals"
    start_date = datetime.date(2026, 12, 7)  # a Monday
    slot_index = 0
    for day_offset in range(5):  # 5 exam days
        date = start_date + datetime.timedelta(days=day_offset)
        for start_time, end_time in (
            (datetime.time(9, 0), datetime.time(11, 0)),
            (datetime.time(14, 0), datetime.time(16, 0)),
        ):
            TimeSlot.objects.create(
                exam_period=exam_period,
                slot_index=slot_index,
                date=date,
                start_time=start_time,
                end_time=end_time,
            )
            slot_index += 1


def unseed_campus(apps, schema_editor):
    apps.get_model("scheduler", "Building").objects.all().delete()  # cascades Floor/Room
    apps.get_model("scheduler", "TimeSlot").objects.filter(exam_period="2026-Fall-Finals").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("scheduler", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_campus, unseed_campus),
    ]
