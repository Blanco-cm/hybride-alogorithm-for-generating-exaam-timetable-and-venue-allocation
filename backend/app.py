'''
from flask import Flask, jsonify, request
from flask_cors import CORS
import mysql.connector
import random
from datetime import datetime, timedelta
import calendar
from prettytable import PrettyTable
import requests

from collections import defaultdict, deque
import copy
import time
import numpy as np
from typing import List, Dict, Any
from functools import lru_cache
import pandas as pd
import json
import pickle
import os
import traceback
import copy
import smtplib
from email.mime.text import MIMEText

app = Flask(__name__)
CORS(app)

# Global variables
notifications = []
custom_start_date = None
custom_end_date = None
timetable_cache = None
custom_holidays = set()  # Initialize custom holidays as an empty set

class Database:
    def __init__(self, host='localhost', user='root', password='', database='bigdata1'):
        self.host = host
        self.user = user
        self.password = password
        self.database = database
        self.connection = None
        self.cursor = None
        self._student_course_cache = None
        self._instructor_cache = None
        self._connect()

    def _connect(self):
        try:
            if self.connection and self.connection.is_connected():
                self.connection.close()
            
            self.connection = mysql.connector.connect(
                host=self.host,
                user=self.user,
                password=self.password,
                database=self.database,
                autocommit=True
            )
            self.cursor = self.connection.cursor(dictionary=True, buffered=True)
        except mysql.connector.Error as err:
            print(f"Error connecting to database: {err}")
            raise
    
    def _ensure_connection(self):
        try:
            if not self.connection or not self.connection.is_connected():
                self._connect()
            if not self.cursor:
                self.cursor = self.connection.cursor(dictionary=True, buffered=True)
            return True
        except mysql.connector.Error as err:
            print(f"Database connection error: {err}")
            return False

    def fetch_courses(self):
        if not self._ensure_connection():
            return []
        try:
            self.cursor.execute("SELECT course_id, course_name, department, exam_type, instructor_id, duration, description FROM courses")
            return self.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in fetch_courses: {err}")
            self._connect()
            return []

    def fetch_venues(self):
        if not self._ensure_connection():
            return []
        try:
            self.cursor.execute("SELECT venue_id, name, room_number, capacity, room_type FROM venues")
            return self.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in fetch_venues: {err}")
            self._connect()
            return []

    def fetch_students(self):
        if not self._ensure_connection():
            return []
        try:
            self.cursor.execute("""
                SELECT student_id, first_name, last_name, email, 
                       phone_number, address, program_name, year,
                       course_id1, course_id2, course_id3, course_id4, course_id5
                FROM students
                ORDER BY last_name ASC
            """)
            return self.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in fetch_students: {err}")
            self._connect()
            return []

    def count_students_per_course(self):
        if not self._ensure_connection():
            return {}
        try:
            query = """
            SELECT 
                c.course_id,
                c.course_name,
                COUNT(DISTINCT s.student_id) as student_count
            FROM courses c
            LEFT JOIN (
                SELECT student_id, course_id1 as course_id FROM students WHERE course_id1 IS NOT NULL
                UNION ALL
                SELECT student_id, course_id2 as course_id FROM students WHERE course_id2 IS NOT NULL
                UNION ALL
                SELECT student_id, course_id3 as course_id FROM students WHERE course_id3 IS NOT NULL
                UNION ALL
                SELECT student_id, course_id4 as course_id FROM students WHERE course_id4 IS NOT NULL
                UNION ALL
                SELECT student_id, course_id5 as course_id FROM students WHERE course_id5 IS NOT NULL
            ) s ON c.course_id = s.course_id
            GROUP BY c.course_id, c.course_name
            HAVING COUNT(DISTINCT s.student_id) > 0
            """
            self.cursor.execute(query)
            results = self.cursor.fetchall()
            return {row['course_id']: {'course_name': row['course_name'], 'student_count': row['student_count']} for row in results}
        except mysql.connector.Error as err:
            print(f"Database error in count_students_per_course: {err}")
            self._connect()
            return {}

    def fetch_instructors(self):
        if not self._ensure_connection():
            return []
        if self._instructor_cache is None:
            try:
                self.cursor.execute("SELECT instructor_id, first_name, last_name FROM instructors")
                self._instructor_cache = self.cursor.fetchall()
            except mysql.connector.Error as err:
                print(f"Database error in fetch_instructors: {err}")
                self._connect()
                return []
        return self._instructor_cache

    def fetch_instructors_with_email(self):
        if not self._ensure_connection():
            return []
        try:
            self.cursor.execute("""
                SELECT instructor_id, first_name, last_name, email 
                FROM instructors
                WHERE email IS NOT NULL
                ORDER BY last_name, first_name
            """)
            return self.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in fetch_instructors_with_email: {err}")
            self._connect()
            return []

    def fetch_students_by_course(self, course_id):
        if not self._ensure_connection():
            return []
        try:
            query = """
            SELECT DISTINCT student_id, first_name, last_name, email, 
                   phone_number, address, program_name, year
            FROM students
            WHERE course_id1 = %s OR course_id2 = %s OR 
                  course_id3 = %s OR course_id4 = %s OR course_id5 = %s
            ORDER BY last_name ASC
            """
            self.cursor.execute(query, (course_id, course_id, course_id, course_id, course_id))
            return self.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in fetch_students_by_course: {err}")
            self._connect()
            return []

    def fetch_venue_by_course(self, course_id):
        if not self._ensure_connection():
            return None
        try:
            query = """
            SELECT v.venue_id, v.name, v.room_number, v.capacity, v.room_type
            FROM courses c
            JOIN venues v ON c.venue_id = v.venue_id
            WHERE c.course_id = %s
            """
            self.cursor.execute(query, (course_id,))
            result = self.cursor.fetchone()
            if result:
                return Venue(result['venue_id'], result['name'], result['room_number'], 
                            result['capacity'], result['room_type'])
            return None
        except mysql.connector.Error as err:
            print(f"Database error in fetch_venue_by_course: {err}")
            self._connect()
            return None

    def precompute_student_courses(self):
        if not self._ensure_connection():
            return {}
        if self._student_course_cache is None:
            try:
                students = self.fetch_students()
                self._student_course_cache = {}
                for student in students:
                    courses = []
                    for field in ['course_id1', 'course_id2', 'course_id3', 'course_id4', 'course_id5']:
                        if field in student and student[field] is not None:
                            courses.append(student[field])
                    self._student_course_cache[student['student_id']] = courses
            except mysql.connector.Error as err:
                print(f"Database error in precompute_student_courses: {err}")
                self._connect()
                return {}
        return self._student_course_cache

    def close(self):
        try:
            if self.cursor:
                self.cursor.close()
            if self.connection and self.connection.is_connected():
                self.connection.close()
        except mysql.connector.Error as err:
            print(f"Error closing database connection: {err}")

class Course:
    # Map exam types to venue types
    EXAM_TYPE_VENUE_MAPPING = {
        'practical': ['Lab'],
        'theory': ['Lecture Hall', 'Classroom'],
        'comppractical': ['compLab'],
        'engpractical': ['engLab'],
        'medpractical': ['medLab']
    }

    # Practical exam types that should not be combined
    NON_COMBINABLE_PRACTICALS = ['comppractical', 'engpractical', 'medpractical']

    def __init__(self, course_id, course_name, department, exam_type, instructor_id, duration, description, student_count=0):
        self.course_id = course_id
        self.course_name = course_name
        self.department = department
        self.exam_type = exam_type
        self.instructor_id = instructor_id
        self.duration = duration
        self.description = description
        self.student_count = student_count
        self.venue_groups = []  # List of tuples (venue, group_size)
        self.scheduled = False
        self.scheduling_issues = []
        self.combined_with = []
        self.is_combined = False
        self.is_primary = False
        self.can_be_combined = exam_type not in self.NON_COMBINABLE_PRACTICALS

    @property
    def required_venue_types(self):
        return self.EXAM_TYPE_VENUE_MAPPING.get(self.exam_type, [])

class Venue:
    def __init__(self, venue_id, name, room_number, capacity, room_type):
        self.venue_id = venue_id
        self.name = name
        self.room_number = room_number
        self.capacity = capacity
        self.room_type = room_type
        
    @property
    def combined_name(self):
        return f"{self.name} {self.room_number}"
    
class TimetableEntry:
    def __init__(self, course, venue, day, date, start_time, end_time, 
                 venue_group=1, combined_courses=None, is_combined=None, is_primary=None):
        self.course = course
        self.venue = venue
        self.day = day
        self.date = date
        self.start_time = start_time
        self.end_time = end_time
        self.venue_group = venue_group
        self.combined_courses = combined_courses if combined_courses else []
        
        # Set is_combined based on input or combined_courses
        if is_combined is not None:
            self.is_combined = is_combined
        else:
            self.is_combined = len(self.combined_courses) > 0
            
        # Set is_primary based on input or default logic
        if is_primary is not None:
            self.is_primary = is_primary
        else:
            # Primary if it's the first course in combined group
            self.is_primary = (self.is_combined and 
                              self.course.course_id == self.combined_courses[0].course_id) if self.combined_courses else False

class StudentTimetable:
    def __init__(self, student_id, first_name, last_name, email, phone_number, 
                 address, program_name, year, courses):
        self.student_id = student_id
        self.first_name = first_name
        self.last_name = last_name
        self.email = email
        self.phone_number = phone_number
        self.address = address
        self.program_name = program_name
        self.year = year
        self.courses = courses
        self.exam_schedule = []  # This will store unique exam entries
        self.chair_allocations = {}  # Key: "courseId_venueGroup", Value: chair_number
        self.processed_courses = set()  # Track which courses we've already added

    def add_exam(self, exam_entry, chair_number):
        # Only add if we haven't processed this course for this student yet
        if exam_entry.course.course_id not in self.processed_courses:
            self.exam_schedule.append({
                'course_id': exam_entry.course.course_id,
                'course_name': exam_entry.course.course_name,
                'exam_type': exam_entry.course.exam_type,
                'venue': exam_entry.venue.combined_name,
                'room_number': exam_entry.venue.room_number,
                'day': exam_entry.day,
                'date': exam_entry.date,
                'start_time': exam_entry.start_time,
                'end_time': exam_entry.end_time,
                'chair_number': chair_number,
                'venue_group': exam_entry.venue_group,
                'combined_courses': [c.course_id for c in exam_entry.combined_courses] if exam_entry.combined_courses else []
            })
            self.processed_courses.add(exam_entry.course.course_id)
        
        # Always update chair allocations (needed for combined courses)
        key = f"{exam_entry.course.course_id}_{exam_entry.venue_group}"
        self.chair_allocations[key] = chair_number
        
class TimetableGenerator:
    BUFFER_TIME = timedelta(hours=1)  # Buffer time between exams
    
    def __init__(self, courses, venues, holidays):
        self.courses = [course for course in courses if course.student_count > 0]
        self.venues = venues
        self.timetable = []
        self.days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
        self.start_times = ["9:00 AM", "11:00 AM", "1:00 PM", "2:00 PM"]
        self.holidays = set(holidays)  # Initialize with national holidays
        self.holidays.update(custom_holidays)  # Add custom holidays
        self.db = None
        self.instructor_unavailability = self.load_instructor_unavailability()
        self.diagnostics = {
            "venue_capacity": {
                "total_required": 0,
                "total_available": sum(v.capacity for v in venues),
                "courses_not_fit": []
            },
            "student_conflicts": [],
            "missing_data": {
                "courses": [],
                "venues": []
            },
            "courses_without_students": [],
            "unscheduled_courses": []
        }
        self._student_course_map = None
        self._conflict_cache = {}

    def get_db(self):
        if self.db is None or not self.db.connection.is_connected():
            self.db = Database()
        return self.db

    def is_holiday(self, date):
        date_str = date.strftime("%d/%m/%Y")
        return date_str in self.holidays
    
    def is_conflicting(self, new_entry):
        for existing_entry in self.timetable:
            if existing_entry.course.course_id == new_entry.course.course_id:
                continue
                
            if existing_entry.day == new_entry.day:
                try:
                    existing_start = datetime.strptime(existing_entry.start_time, "%I:%M %p")
                    existing_end = existing_start + timedelta(hours=existing_entry.course.duration)
                    new_start = datetime.strptime(new_entry.start_time, "%I:%M %p")
                    new_end = new_start + timedelta(hours=new_entry.course.duration)
                        
                    existing_students = set(sid for sid, courses in self.student_course_map.items() 
                                        if existing_entry.course.course_id in courses)
                    new_students = set(sid for sid, courses in self.student_course_map.items() 
                                    if new_entry.course.course_id in courses)
                    common_students = existing_students & new_students
                    
                    if not common_students:
                        continue
                    
                    # Check if new exam overlaps with existing exam including buffer time
                    if (new_start < existing_end + self.BUFFER_TIME) and (new_end + self.BUFFER_TIME > existing_start):
                        return True
                        
                except ValueError:
                    continue
        return False

    def is_venue_available(self, venue, date, start_time, duration):
        """Check if venue is completely free during the proposed time including buffer"""
        try:
            proposed_start = datetime.strptime(start_time, "%I:%M %p")
            proposed_end = proposed_start + timedelta(hours=duration) + self.BUFFER_TIME
            
            for entry in self.timetable:
                if entry.venue.venue_id == venue.venue_id and entry.date == date:
                    existing_start = datetime.strptime(entry.start_time, "%I:%M %p")
                    existing_end = existing_start + timedelta(hours=entry.course.duration) + self.BUFFER_TIME
                    
                    # Check if proposed time overlaps with any existing exam in this venue
                    if (proposed_start < existing_end) and (proposed_end > existing_start):
                        return False
            return True
        except ValueError:
            return False
    

    def pre_validation_checks(self):
        total_required = sum(c.student_count for c in self.courses)
        total_available = sum(v.capacity for v in self.venues)
        self.diagnostics["venue_capacity"]["total_required"] = total_required
        self.diagnostics["venue_capacity"]["total_available"] = total_available
        
        for course in self.courses:
            required_venue_types = course.required_venue_types
            suitable_venues = [v for v in self.venues if v.room_type in required_venue_types]
            
            if not suitable_venues:
                issue = f"No suitable venue type found for {course.course_name} (needs {course.required_venue_types})"
                self.diagnostics["missing_data"]["venues"].append(issue)
                course.scheduling_issues.append(issue)
                continue
                
            total_suitable_capacity = sum(v.capacity for v in suitable_venues)
            max_venue_capacity = max(v.capacity for v in suitable_venues)
            
            if course.student_count > total_suitable_capacity:
                issue = f"{course.course_name} needs {course.student_count} seats but only {total_suitable_capacity} available in suitable venues"
                self.diagnostics["venue_capacity"]["courses_not_fit"].append(issue)
                course.scheduling_issues.append(issue)
        
        for course in self.courses:
            if not all([course.course_id, course.course_name, course.exam_type, course.instructor_id]):
                issue = f"Course {course.course_id} missing required data"
                self.diagnostics["missing_data"]["courses"].append(issue)
                course.scheduling_issues.append(issue)
        
        if total_required > total_available * 3:
            return False, "Insufficient venue capacity for all exams"
        
        return True, "Pre-validation checks passed"
    
    
    def is_exam_in_progress(self, venue, date, time):
        """Check if there's an exam currently in progress at this venue"""
        current_time = datetime.strptime(time, "%I:%M %p")
        for entry in self.timetable:
            if entry.venue.venue_id == venue.venue_id and entry.date == date:
                exam_start = datetime.strptime(entry.start_time, "%I:%M %p")
                exam_end = exam_start + timedelta(hours=entry.course.duration)
                if exam_start <= current_time <= exam_end:
                    return True
        return False
    
    
    def load_instructor_unavailability(self):
        db = self.get_db()
        try:
            db.cursor.execute("""
                SELECT instructor_id, unavailable_date 
                FROM instructor_availability
            """)
            records = db.cursor.fetchall()
            
            # Create a dictionary: {instructor_id: set(unavailable_dates)}
            unavailability = defaultdict(set)
            for record in records:
                unavailability[record['instructor_id']].add(record['unavailable_date'].strftime("%Y-%m-%d"))
            return unavailability
        except Exception as e:
            print(f"Error loading instructor unavailability: {str(e)}")
            return defaultdict(set)
    
    def is_instructor_available(self, instructor_id, date):
        # Check if instructor is unavailable on this date
        return date not in self.instructor_unavailability.get(instructor_id, set())
    
    def find_courses_to_combine(self, available_courses, available_venues, date=None, day=None):
        """Find groups of courses that can be scheduled together in the same venue"""
        combined_groups = []
        remaining_courses = [c for c in available_courses if c.can_be_combined]  # Only consider combinable courses
        remaining_courses.sort(key=lambda x: x.student_count)
        
        while remaining_courses:
            current_course = remaining_courses.pop(0)
            suitable_venues = [v for v in available_venues 
                            if v.room_type in current_course.required_venue_types]
            
            if not suitable_venues:
                continue
                
            combined = [current_course]
            allowed_venue_types = set(current_course.required_venue_types)
            total_students = current_course.student_count
            best_venue = None
            proposed_start_time = None  # Track the proposed start time
            
            for other_course in remaining_courses[:]:
                # Skip if this course shouldn't be combined
                if not other_course.can_be_combined:
                    continue
                    
                # 1. Check student conflicts between current group and potential new course
                conflict = False
                students_in_combined = set()
                
                # Get all students in current combined group
                for existing_course in combined:
                    students_in_combined.update(
                        sid for sid, courses in self.student_course_map.items() 
                        if existing_course.course_id in courses
                    )
                
                # Get students in potential new course
                students_in_new = set(
                    sid for sid, courses in self.student_course_map.items() 
                    if other_course.course_id in courses
                )
                
                # Check if any student would be in both groups
                if students_in_combined & students_in_new:
                    conflict = True
                
                # 2. Check if adding this course would create same-time exams for any student
                if not conflict and date and day and proposed_start_time:
                    # Get all courses this student is taking
                    for student_id in students_in_new:
                        student_courses = self.student_course_map.get(student_id, [])
                        for course_id in student_courses:
                            if course_id == other_course.course_id:
                                continue
                                
                            # Check if student has another exam at this time
                            for entry in self.timetable:
                                if entry.course.course_id == course_id and \
                                entry.date == date and \
                                entry.start_time == proposed_start_time:
                                    conflict = True
                                    break
                            if conflict:
                                break
                        if conflict:
                            break
                
                if conflict:
                    continue
                    
                # Check venue compatibility
                new_allowed = allowed_venue_types.intersection(other_course.required_venue_types)
                if not new_allowed:
                    continue
                    
                combined_students = total_students + other_course.student_count
                num_courses = len(combined) + 1  # Adding current other_course
                required_capacity = combined_students + 2 * (num_courses - 1)  # 2-chair gap between courses
                
                suitable_combined_venues = [v for v in suitable_venues 
                                        if v.room_type in new_allowed 
                                        and v.capacity >= required_capacity]
                
                if suitable_combined_venues:
                    # If date and day are provided, check time slot availability
                    if date and day:
                        longest_duration = max(c.duration for c in combined + [other_course])
                        suitable_time_slot = None
                        
                        for time_slot in self.start_times:
                            temp_entry = TimetableEntry(
                                course=current_course,
                                venue=suitable_combined_venues[0],
                                day=day,
                                date=date,
                                start_time=time_slot,
                                end_time=self.calculate_end_time(time_slot, longest_duration),
                                venue_group=1,
                                combined_courses=combined[1:] + [other_course]
                            )
                            
                            if not self.is_conflicting(temp_entry) and \
                            all(self.is_venue_available(v, date, time_slot, longest_duration) 
                                for v in suitable_combined_venues):
                                suitable_time_slot = time_slot
                                proposed_start_time = time_slot  # Set the proposed start time
                                break
                        
                        if not suitable_time_slot:
                            continue
                    
                    combined.append(other_course)
                    total_students = combined_students
                    remaining_courses.remove(other_course)
                    allowed_venue_types = new_allowed
                    best_venue = min(suitable_combined_venues, key=lambda x: x.capacity)
            
            if len(combined) > 1 and best_venue:
                longest_duration = max(c.duration for c in combined)
                combined_groups.append({
                    "courses": combined,
                    "venue": best_venue,
                    "total_students": total_students,
                    "allowed_venue_types": list(allowed_venue_types),
                    "required_capacity": required_capacity,
                    "duration": longest_duration,
                    "start_time": proposed_start_time  # Include the start time in the group info
                })
        
        return combined_groups

    def schedule_combined_courses(self, available_courses, available_venues, date, day):
        combined_groups = []
        remaining_courses = [c for c in available_courses if c.can_be_combined]  # Only combinable courses
        remaining_courses.sort(key=lambda x: x.student_count)
        
        while remaining_courses:
            current_course = remaining_courses.pop(0)
            suitable_venues = [v for v in available_venues 
                            if v.room_type in current_course.required_venue_types]
            
            if not suitable_venues:
                continue
                
            combined = [current_course]
            allowed_venue_types = set(current_course.required_venue_types)
            total_students = current_course.student_count
            best_venue = None
            
            for other_course in remaining_courses[:]:
                # Skip non-combinable courses
                if not other_course.can_be_combined:
                    continue
                    
                # Check student conflicts
                conflict = False
                for existing_course in combined:
                    students1 = set(sid for sid, courses in self.student_course_map.items() 
                                if existing_course.course_id in courses)
                    students2 = set(sid for sid, courses in self.student_course_map.items() 
                                if other_course.course_id in courses)
                    if students1 & students2:
                        conflict = True
                        break
                if conflict:
                    continue
                    
                # Check venue compatibility
                new_allowed = allowed_venue_types.intersection(other_course.required_venue_types)
                if not new_allowed:
                    continue
                    
                combined_students = total_students + other_course.student_count
                num_courses = len(combined) + 1
                required_capacity = combined_students + 2 * (num_courses - 1)  # 2-chair gap
                
                suitable_combined_venues = [v for v in suitable_venues 
                                        if v.room_type in new_allowed 
                                        and v.capacity >= required_capacity]
                
                if suitable_combined_venues:
                    # Find longest duration in the group
                    longest_duration = max(c.duration for c in combined + [other_course])
                    
                    # Find time slot that works for all venues in the group
                    suitable_time_slot = None
                    for time_slot in self.start_times:
                        # Check all venues in the group
                        all_venues_available = True
                        for venue in suitable_combined_venues:
                            if not self.is_venue_available(venue, date, time_slot, longest_duration):
                                all_venues_available = False
                                break
                        
                        if not all_venues_available:
                            continue
                            
                        # Check student conflicts
                        temp_entry = TimetableEntry(
                            course=current_course,
                            venue=suitable_combined_venues[0],
                            day=day,
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, longest_duration),
                            venue_group=1,
                            combined_courses=combined[1:] + [other_course]
                        )
                        
                        if not self.is_conflicting(temp_entry):
                            suitable_time_slot = time_slot
                            best_venue = min(suitable_combined_venues, key=lambda x: x.capacity)
                            break
                    
                    if suitable_time_slot:
                        combined.append(other_course)
                        total_students = combined_students
                        remaining_courses.remove(other_course)
                        allowed_venue_types = new_allowed
        
            if len(combined) > 1 and best_venue:
                longest_duration = max(c.duration for c in combined)
                combined_groups.append({
                    "courses": combined,
                    "venue": best_venue,
                    "total_students": total_students,
                    "allowed_venue_types": list(allowed_venue_types),
                    "required_capacity": required_capacity,
                    "duration": longest_duration  # Use longest duration for the group
                })
        
        return combined_groups

    def split_course_to_venues(self, course, available_venues):
        venue_groups = []
        remaining_students = course.student_count
        suitable_venues = sorted(
            [v for v in available_venues if v.room_type in course.required_venue_types],
            key=lambda x: -x.capacity
        )
        
        if not suitable_venues:
            return []
            
        while remaining_students > 0 and suitable_venues:
            venue = suitable_venues[0]
            group_size = min(venue.capacity, remaining_students)
            venue_groups.append((venue, group_size))
            remaining_students -= group_size
            suitable_venues.remove(venue)
        
        if remaining_students > 0:
            return []
            
        return venue_groups

    def generate_timetable(self, start_date, end_date, max_days=10):
        self.timetable = []
        current_date = start_date
        days_count = 0

        db = self.get_db()
        is_valid, validation_msg = self.pre_validation_checks()
        if not is_valid:
            db.close()
            return {
                "success": False,
                "message": validation_msg,
                "diagnostics": self.diagnostics
            }

        unscheduled_courses = [course for course in self.courses if not course.scheduled]
        sorted_courses = sorted(unscheduled_courses, key=lambda x: -x.student_count)

        while current_date <= end_date and days_count < max_days and sorted_courses:
            date_str = current_date.strftime("%Y-%m-%d")
            if not self.is_holiday(current_date) and current_date.strftime("%A") in self.days:
                day = current_date.strftime("%A")
                date = current_date.strftime("%Y-%m-%d")
                
                used_venues = {entry.venue.venue_id for entry in self.timetable 
                            if entry.date == date}
                available_venues = [v for v in self.venues 
                                if v.venue_id not in used_venues]
                
                available_courses = [c for c in sorted_courses if not c.scheduled]
                
                # 1. First schedule combined courses with strict buffer enforcement
                combined_groups = self.find_courses_to_combine(available_courses, available_venues)
                
                for group in combined_groups:
                    if not group["courses"]:
                        continue
                        
                    # Use the longest duration in the group plus buffer
                    longest_duration = max(c.duration for c in group["courses"])
                    suitable_time_slot = None
                    
                    for time_slot in self.start_times:
                        # Check venue availability with buffer time
                        venue_available = True
                        proposed_start = datetime.strptime(time_slot, "%I:%M %p")
                        proposed_end = proposed_start + timedelta(hours=longest_duration) + self.BUFFER_TIME
                        
                        # Check if venue is free during this entire period
                        for existing_entry in self.timetable:
                            if existing_entry.venue.venue_id == group["venue"].venue_id and existing_entry.date == date:
                                existing_start = datetime.strptime(existing_entry.start_time, "%I:%M %p")
                                existing_end = existing_start + timedelta(hours=existing_entry.course.duration) + self.BUFFER_TIME
                                
                                if (proposed_start < existing_end) and (proposed_end > existing_start):
                                    venue_available = False
                                    break
                        
                        if not venue_available:
                            continue
                        
                        # Check student conflicts
                        temp_entry = TimetableEntry(
                            course=group["courses"][0],
                            venue=group["venue"],
                            day=day,
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, longest_duration),
                            venue_group=1,
                            combined_courses=group["courses"][1:]
                        )
                        
                        if not self.is_conflicting(temp_entry):
                            suitable_time_slot = time_slot
                            break
                    
                    if not suitable_time_slot:
                        issue = f"No suitable time slot found for combined courses on {date}"
                        for course in group["courses"]:
                            course.scheduling_issues.append(issue)
                        continue
                    
                    start_time = suitable_time_slot
                    end_time = self.calculate_end_time(start_time, longest_duration)
                    
                    primary_course = group["courses"][0]
                    primary_course.is_combined = True
                    primary_course.is_primary = True
                    
                    new_entry = TimetableEntry(
                        course=primary_course,
                        venue=group["venue"],
                        day=day,
                        date=date,
                        start_time=start_time,
                        end_time=end_time,
                        venue_group=1,
                        combined_courses=group["courses"][1:],
                        is_combined=True,
                        is_primary=True
                    )
                    
                    for c in group["courses"][1:]:
                        c.is_combined = True
                        c.is_primary = False
                    
                    for course in group["courses"]:
                        course.scheduled = True
                        course.combined_with = [c.course_id for c in group["courses"] if c != course]
                        if course in sorted_courses:
                            sorted_courses.remove(course)
                    
                    self.timetable.append(new_entry)
                    
                    if group["venue"] in available_venues:
                        available_venues.remove(group["venue"])
                
                for course in available_courses[:]:
                    if not self.is_instructor_available(course.instructor_id, date_str):
                        course.scheduling_issues.append(
                            f"Instructor unavailable on {date_str}"
                        )
                        continue
                # 2. Schedule non-combined courses with buffer enforcement
                for course in sorted_courses[:]:
                    if course.scheduled or course.student_count == 0 or course.is_combined:
                        continue
                        
                    venue_groups = self.split_course_to_venues(course, available_venues)
                    
                    if not venue_groups:
                        issue = f"No suitable venues available on {date} for {course.course_name}"
                        course.scheduling_issues.append(issue)
                        continue
                        
                    # Find suitable time slot considering buffer time
                    suitable_time_slot = None
                    for time_slot in self.start_times:
                        # Check if all venues in the group are available
                        all_venues_available = True
                        proposed_start = datetime.strptime(time_slot, "%I:%M %p")
                        proposed_end = proposed_start + timedelta(hours=course.duration) + self.BUFFER_TIME
                        
                        for venue, _ in venue_groups:
                            # Check venue availability with buffer time
                            venue_available = True
                            for existing_entry in self.timetable:
                                if existing_entry.venue.venue_id == venue.venue_id and existing_entry.date == date:
                                    existing_start = datetime.strptime(existing_entry.start_time, "%I:%M %p")
                                    existing_end = existing_start + timedelta(hours=existing_entry.course.duration) + self.BUFFER_TIME
                                    
                                    if (proposed_start < existing_end) and (proposed_end > existing_start):
                                        venue_available = False
                                        break
                            
                            if not venue_available:
                                all_venues_available = False
                                break
                        
                        if not all_venues_available:
                            continue
                        
                        # Check student conflicts
                        temp_entry = TimetableEntry(
                            course=course,
                            venue=venue_groups[0][0],
                            day=day,
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, course.duration),
                            venue_group=1
                        )
                        
                        if not self.is_conflicting(temp_entry):
                            suitable_time_slot = time_slot
                            break
                    
                    if not suitable_time_slot:
                        issue = f"No suitable time slot found on {date} for {course.course_name}"
                        course.scheduling_issues.append(issue)
                        continue
                    
                    start_time = suitable_time_slot
                    end_time = self.calculate_end_time(start_time, course.duration)
                    
                    entries_added = []
                    for group_num, (venue, group_size) in enumerate(venue_groups, 1):
                        new_entry = TimetableEntry(
                            course=course,
                            venue=venue,
                            day=day,
                            date=date,
                            start_time=start_time,
                            end_time=end_time,
                            venue_group=group_num
                        )
                        
                        self.timetable.append(new_entry)
                        entries_added.append(new_entry)
                        course.venue_groups.append((venue, group_size))
                    
                    if len(entries_added) == len(venue_groups):
                        course.scheduled = True
                        if course in sorted_courses:
                            sorted_courses.remove(course)
                    else:
                        for entry in entries_added:
                            if entry in self.timetable:
                                self.timetable.remove(entry)
                        course.venue_groups = []
            
            current_date += timedelta(days=1)
            days_count += 1

        self.schedule_remaining_courses(start_date, end_date, 
                                    [c.course_id for c in sorted_courses])
        
        unscheduled = []
        for course in self.courses:
            if not course.scheduled and course.student_count > 0:
                unscheduled.append({
                    "course_id": course.course_id,
                    "course_name": course.course_name,
                    "student_count": course.student_count,
                    "issues": course.scheduling_issues if course.scheduling_issues else ["No suitable time slot found within the given constraints"]
                })
        
        self.diagnostics["unscheduled_courses"] = unscheduled
        
        db.close()
        return {
            "success": True,
            "message": "Timetable generated successfully",
            "unscheduled_courses": [c.course_id for c in sorted_courses],
            "diagnostics": self.diagnostics
        }

    def calculate_end_time(self, start_time, duration):
        try:
            start_hour = int(start_time.split(":")[0])
            if "PM" in start_time and start_hour != 12:
                start_hour += 12
            end_time_hour = start_hour + duration
            
            if end_time_hour >= 24:
                end_time_hour -= 24
            
            return f"{end_time_hour % 12 or 12}:00 {'PM' if end_time_hour >= 12 else 'AM'}"
        except Exception:
            return f"{int(start_time.split(':')[0]) + duration}:00 {start_time.split()[-1]}"

    def schedule_remaining_courses(self, start_date, end_date, unscheduled_course_ids):
        current_date = start_date
        remaining_courses = [c for c in self.courses 
                            if c.course_id in unscheduled_course_ids 
                            and not c.scheduled 
                            and c.student_count > 0]
        
        while current_date <= end_date and remaining_courses:
            if not self.is_holiday(current_date) and current_date.strftime("%A") in self.days:
                day = current_date.strftime("%A")
                date = current_date.strftime("%Y-%m-%d")
                
                available_venues = [v for v in self.venues]
                combined_groups = self.find_courses_to_combine(remaining_courses, available_venues)
                
                for group in combined_groups:
                    if not group["courses"]:
                        continue
                        
                    # Find suitable time slot with buffer time
                    longest_duration = max(c.duration for c in group["courses"])
                    suitable_time_slot = None
                    
                    for time_slot in self.start_times:
                        temp_entry = TimetableEntry(
                            course=group["courses"][0],
                            venue=group["venue"],
                            day=day,
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, longest_duration),
                            venue_group=1,
                            combined_courses=group["courses"][1:]
                        )
                        
                        if not self.is_conflicting(temp_entry) and \
                           self.is_venue_available(group["venue"], date, time_slot, longest_duration):
                            suitable_time_slot = time_slot
                            break
                    
                    if not suitable_time_slot:
                        issue = f"No suitable time slot found for combined courses on {date}"
                        for course in group["courses"]:
                            course.scheduling_issues.append(issue)
                        continue
                    
                    start_time = suitable_time_slot
                    duration = longest_duration
                    end_time = self.calculate_end_time(start_time, duration)
                    
                    primary_course = group["courses"][0]
                    primary_course.is_combined = True
                    primary_course.is_primary = True
                    
                    new_entry = TimetableEntry(
                        course=primary_course,
                        venue=group["venue"],
                        day=day,
                        date=date,
                        start_time=start_time,
                        end_time=end_time,
                        venue_group=1,
                        combined_courses=group["courses"][1:]
                    )
                    
                    for c in group["courses"][1:]:
                        c.is_combined = True
                        c.is_primary = False
                    
                    for course in group["courses"]:
                        course.scheduled = True
                        course.combined_with = [c.course_id for c in group["courses"] if c != course]
                        if course in remaining_courses:
                            remaining_courses.remove(course)
                    
                    self.timetable.append(new_entry)
                    
                    if group["venue"] in available_venues:
                        available_venues.remove(group["venue"])
                
                for course in remaining_courses[:]:
                    if course.scheduled or course.is_combined:
                        continue
                        
                    available_venues = [v for v in self.venues]
                    available_venues.sort(key=lambda x: -x.capacity)
                    
                    venue_groups = []
                    remaining_students = course.student_count
                    
                    while remaining_students > 0 and available_venues:
                        venue = available_venues[0]
                        group_size = min(venue.capacity, remaining_students)
                        venue_groups.append((venue, group_size))
                        remaining_students -= group_size
                        available_venues.remove(venue)
                    
                    if remaining_students > 0:
                        issue = f"Not enough capacity even after relaxing constraints (remaining students: {remaining_students})"
                        course.scheduling_issues.append(issue)
                        continue
                    
                    # Find suitable time slot with buffer time
                    suitable_time_slot = None
                    for time_slot in self.start_times:
                        temp_entry = TimetableEntry(
                            course=course,
                            venue=venue_groups[0][0],
                            day=day,
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, course.duration),
                            venue_group=1
                        )
                        
                        if not self.is_conflicting(temp_entry) and \
                           all(self.is_venue_available(venue, date, time_slot, course.duration) 
                           for venue, _ in venue_groups):
                            suitable_time_slot = time_slot
                            break
                    
                    if not suitable_time_slot:
                        issue = f"No suitable time slot found even after relaxing constraints"
                        course.scheduling_issues.append(issue)
                        continue
                    
                    start_time = suitable_time_slot
                    end_time = self.calculate_end_time(start_time, course.duration)
                    
                    entries_added = []
                    for group_num, (venue, group_size) in enumerate(venue_groups, 1):
                        new_entry = TimetableEntry(
                            course=course,
                            venue=venue,
                            day=day,
                            date=date,
                            start_time=start_time,
                            end_time=end_time,
                            venue_group=group_num
                        )
                        
                        self.timetable.append(new_entry)
                        entries_added.append(new_entry)
                        course.venue_groups.append((venue, group_size))
                    
                    if len(entries_added) == len(venue_groups):
                        course.scheduled = True
                        if course in remaining_courses:
                            remaining_courses.remove(course)
                    else:
                        for entry in entries_added:
                            if entry in self.timetable:
                                self.timetable.remove(entry)
                        course.venue_groups = []
            
            current_date += timedelta(days=1)

    @staticmethod
    def are_entries_conflicting(entry1, entry2, student_course_map):
        if entry1.course.course_id == entry2.course.course_id:
            return False
        if entry1.date != entry2.date:
            return False

        try:
            start1 = datetime.strptime(entry1.start_time, "%I:%M %p")
            end1 = start1 + timedelta(hours=entry1.course.duration) + TimetableGenerator.BUFFER_TIME
            start2 = datetime.strptime(entry2.start_time, "%I:%M %p")
            end2 = start2 + timedelta(hours=entry2.course.duration) + TimetableGenerator.BUFFER_TIME
        except ValueError:
            return False

        students1 = set(sid for sid, courses in student_course_map.items() if entry1.course.course_id in courses)
        students2 = set(sid for sid, courses in student_course_map.items() if entry2.course.course_id in courses)
        common_students = students1 & students2
        if not common_students:
            return False

        if (start1 < end2) and (start2 < end1):
            return True
        return False

    def get_student_courses(self, student_id):
        db = self.get_db()
        try:
            query = """
            SELECT c.course_id, c.course_name, c.department, c.exam_type
            FROM courses c
            WHERE c.course_id IN (
                SELECT course_id1 FROM students WHERE student_id = %s
                UNION
                SELECT course_id2 FROM students WHERE student_id = %s
                UNION
                SELECT course_id3 FROM students WHERE student_id = %s
                UNION
                SELECT course_id4 FROM students WHERE student_id = %s
                UNION
                SELECT course_id5 FROM students WHERE student_id = %s
            )
            """
            db.cursor.execute(query, (student_id, student_id, student_id, student_id, student_id))
            return db.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in get_student_courses: {err}")
            return []

    @property
    def student_course_map(self):
        if self._student_course_map is None:
            db = self.get_db()
            self._student_course_map = db.precompute_student_courses()
        return self._student_course_map



class HillClimbingOptimizer:
    def __init__(self, timetable: List[TimetableEntry], student_course_map: dict, venues: List[Venue], courses: List[Course], max_iterations=3):
        self.original_timetable = copy.deepcopy(timetable)
        self.current_timetable = copy.deepcopy(timetable)
        self.best_timetable = copy.deepcopy(timetable)
        self.student_course_map = student_course_map
        self.venues = venues
        self.courses = courses  # Add courses list
        self.max_iterations = max_iterations
        self.best_score = self.evaluate_timetable(self.best_timetable)
        self.history = []
        self.start_times = ["9:00 AM", "11:00 AM", "1:00 PM", "2:00 PM"]
        
        # Identify courses that must be split (student count > max venue capacity)
        self.courses_requiring_splitting = self.identify_courses_requiring_splitting()
        
    def identify_courses_requiring_splitting(self):
        """Identify courses where student count exceeds largest suitable venue capacity"""
        courses_requiring_splitting = set()
        venue_capacity_by_type = defaultdict(list)
        
        # Group venues by type and collect capacities
        for venue in self.venues:
            venue_capacity_by_type[venue.room_type].append(venue.capacity)
        
        # Find max capacity for each venue type
        max_capacities = {}
        for venue_type, capacities in venue_capacity_by_type.items():
            max_capacities[venue_type] = max(capacities) if capacities else 0
        
        # Check each course in the courses list
        for course in self.courses:
            if course.course_id in courses_requiring_splitting:
                continue
                
            required_types = course.required_venue_types
            max_available = 0
            for venue_type in required_types:
                if venue_type in max_capacities:
                    max_available = max(max_available, max_capacities[venue_type])
            
            if course.student_count > max_available > 0:
                courses_requiring_splitting.add(course.course_id)
        
        return courses_requiring_splitting
        
    def enforce_splitting_constraints(self, timetable: List[TimetableEntry]) -> List[TimetableEntry]:
        """Ensure courses requiring splitting are properly divided across venues"""
        new_timetable = []
        processed_courses = set()
        
        # First process all entries for courses requiring splitting
        for course_id in self.courses_requiring_splitting:
            if course_id in processed_courses:
                continue
                
            # Find the course in our courses list instead of timetable_generator
            course = next((c for c in self.courses if c.course_id == course_id), None)
            if not course:
                continue
                
            # Find all existing entries for this course
            course_entries = [e for e in timetable if e.course.course_id == course_id]
            
            # If already properly split, keep as is
            if len(course_entries) > 1:
                new_timetable.extend(course_entries)
                processed_courses.add(course_id)
                continue
                
            # Need to split this course
            required_types = course.required_venue_types
            suitable_venues = [v for v in self.venues 
                            if v.room_type in required_types]
            
            if not suitable_venues:
                continue
                
            # Sort venues by capacity descending
            suitable_venues.sort(key=lambda x: -x.capacity)
            remaining_students = course.student_count
            venue_groups = []
            
            while remaining_students > 0 and suitable_venues:
                venue = suitable_venues.pop(0)
                group_size = min(venue.capacity, remaining_students)
                venue_groups.append((venue, group_size))
                remaining_students -= group_size
            
            if remaining_students > 0:
                continue
                
            # Create new entries for each venue group
            for group_num, (venue, group_size) in enumerate(venue_groups, 1):
                new_course = copy.deepcopy(course)
                new_course.student_count = group_size
                
                # Find best time slot that doesn't conflict with existing exams
                best_date = None
                best_time = None
                min_conflicts = float('inf')
                
                for date in self.get_available_dates():
                    for time_slot in self.start_times:
                        temp_entry = TimetableEntry(
                            course=new_course,
                            venue=venue,
                            day=datetime.strptime(date, "%Y-%m-%d").strftime("%A"),
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, new_course.duration),
                            venue_group=group_num
                        )
                        
                        # Check conflicts with existing timetable
                        conflicts = 0
                        for existing_entry in timetable + new_timetable:
                            if existing_entry.course.course_id == course_id:
                                continue
                            if self.are_entries_conflicting(temp_entry, existing_entry):
                                conflicts += 1
                        
                        if conflicts < min_conflicts:
                            min_conflicts = conflicts
                            best_date = date
                            best_time = time_slot
                
                if best_date and best_time:
                    new_entry = TimetableEntry(
                        course=new_course,
                        venue=venue,
                        day=datetime.strptime(best_date, "%Y-%m-%d").strftime("%A"),
                        date=best_date,
                        start_time=best_time,
                        end_time=self.calculate_end_time(best_time, new_course.duration),
                        venue_group=group_num
                    )
                    new_timetable.append(new_entry)
                    processed_courses.add(course_id)
        
        # Add all other entries that don't require splitting
        for entry in timetable:
            if entry.course.course_id not in self.courses_requiring_splitting:
                new_timetable.append(entry)
        
        return new_timetable
    
    def verify_split_courses(self):
        """Verify all courses requiring splitting were properly divided"""
        for course_id in self.courses_requiring_splitting:
            course_entries = [e for e in self.best_timetable if e.course.course_id == course_id]
            if len(course_entries) <= 1:
                print(f"Warning: Course {course_id} required splitting but wasn't properly divided")
                
                # Emergency splitting if not properly divided
                if course_entries:
                    single_entry = course_entries[0]
                    self.best_timetable = [e for e in self.best_timetable if e.course.course_id != course_id]
                    
                    # Force split with more aggressive approach
                    split_entries = self.force_split_course(single_entry)
                    if split_entries:
                        self.best_timetable.extend(split_entries)
                        print(f"Emergency split performed for course {course_id} into {len(split_entries)} groups")
                    else:
                        print(f"Failed to split course {course_id} - no suitable venues")

    def force_split_course(self, entry: TimetableEntry) -> List[TimetableEntry]:
        """Force split a course across any available venues"""
        course = entry.course
        required_types = course.required_venue_types
        suitable_venues = [v for v in self.venues 
                        if v.room_type in required_types]
        
        if not suitable_venues:
            return []
            
        suitable_venues.sort(key=lambda x: -x.capacity)
        remaining_students = course.student_count
        new_entries = []
        group_num = 1
        
        while remaining_students > 0 and suitable_venues:
            venue = suitable_venues.pop(0)
            group_size = min(venue.capacity, remaining_students)
            
            new_course = copy.deepcopy(course)
            new_course.student_count = group_size
            
            # Find the least conflicting time slot
            best_date = None
            best_time = None
            min_conflicts = float('inf')
            
            for date in self.get_available_dates():
                for time_slot in self.timetable_generator.start_times:
                    temp_entry = TimetableEntry(
                        course=new_course,
                        venue=venue,
                        day=datetime.strptime(date, "%Y-%m-%d").strftime("%A"),
                        date=date,
                        start_time=time_slot,
                        end_time=self.timetable_generator.calculate_end_time(time_slot, new_course.duration),
                        venue_group=group_num
                    )
                    
                    conflicts = 0
                    for existing_entry in self.best_timetable:
                        if self.are_entries_conflicting(temp_entry, existing_entry):
                            conflicts += 1
                    
                    if conflicts < min_conflicts:
                        min_conflicts = conflicts
                        best_date = date
                        best_time = time_slot
            
            if best_date and best_time:
                new_entry = TimetableEntry(
                    course=new_course,
                    venue=venue,
                    day=datetime.strptime(best_date, "%Y-%m-%d").strftime("%A"),
                    date=best_date,
                    start_time=best_time,
                    end_time=self.timetable_generator.calculate_end_time(best_time, new_course.duration),
                    venue_group=group_num
                )
                new_entries.append(new_entry)
                remaining_students -= group_size
                group_num += 1
        
        return new_entries if remaining_students == 0 else []

  
    def evaluate_timetable(self, timetable: List[TimetableEntry]) -> float:
        """Evaluate the quality of the timetable with higher scores being better"""
        conflicts = 0
        venue_utilization = []
        daily_load = defaultdict(int)
        venue_usage = defaultdict(int)
        capacity_violations = 0
        
        for i in range(len(timetable)):
            entry1 = timetable[i]
            daily_load[entry1.date] += 1
            venue_utilization.append(entry1.course.student_count / entry1.venue.capacity)
            venue_usage[entry1.venue.venue_id] += 1
            
            if entry1.course.student_count > entry1.venue.capacity:
                capacity_violations += 1
            
            for j in range(i + 1, len(timetable)):
                entry2 = timetable[j]
                if self.are_entries_conflicting(entry1, entry2):
                    conflicts += 1
        
        avg_utilization = np.mean(venue_utilization) if venue_utilization else 0
        max_daily = max(daily_load.values(), default=0)
        venue_overuse_penalty = sum(max(0, count - 3) * 50 for count in venue_usage.values())
        capacity_penalty = capacity_violations * 200
        
        score = (-conflicts * 100) + (avg_utilization * 200) - (max_daily * 50) - venue_overuse_penalty - capacity_penalty
        return score
    def are_entries_conflicting(self, entry1, entry2):
        """Check if two timetable entries conflict including buffer time and combined courses"""
        if entry1.course.course_id == entry2.course.course_id:
            return False
        if entry1.date != entry2.date:
            return False

        try:
            start1 = datetime.strptime(entry1.start_time, "%I:%M %p")
            end1 = start1 + timedelta(hours=entry1.course.duration) + TimetableGenerator.BUFFER_TIME
            start2 = datetime.strptime(entry2.start_time, "%I:%M %p")
            end2 = start2 + timedelta(hours=entry2.course.duration) + TimetableGenerator.BUFFER_TIME
        except ValueError:
            return False

        students1 = set()
        if entry1.is_combined:
            students1.update(
                sid for sid, courses in self.student_course_map.items()
                if entry1.course.course_id in courses or
                any(c.course_id in courses for c in entry1.combined_courses)
            )
        else:
            students1.update(
                sid for sid, courses in self.student_course_map.items()
                if entry1.course.course_id in courses
            )
        
        students2 = set()
        if entry2.is_combined:
            students2.update(
                sid for sid, courses in self.student_course_map.items()
                if entry2.course.course_id in courses or
                any(c.course_id in courses for c in entry2.combined_courses)
            )
        else:
            students2.update(
                sid for sid, courses in self.student_course_map.items()
                if entry2.course.course_id in courses
            )
        
        common_students = students1 & students2
        
        if not common_students:
            return False

        if (start1 < end2) and (start2 < end1):
            return True
        return False
    def calculate_end_time(self, start_time, duration):
        """Helper method to calculate end time without needing TimetableGenerator"""
        try:
            start_hour = int(start_time.split(":")[0])
            if "PM" in start_time and start_hour != 12:
                start_hour += 12
            end_time_hour = start_hour + duration
            
            if end_time_hour >= 24:
                end_time_hour -= 24
            
            return f"{end_time_hour % 12 or 12}:00 {'PM' if end_time_hour >= 12 else 'AM'}"
        except Exception:
            return f"{int(start_time.split(':')[0]) + duration}:00 {start_time.split()[-1]}"

    def generate_neighbor(self, timetable: List[TimetableEntry]) -> List[TimetableEntry]:
        """Generate a neighboring solution with enforced splitting constraints"""
        neighbor = copy.deepcopy(timetable)
        modification_type = random.choice(['swap', 'reschedule', 'change_venue', 'split_venue'])
        
        # First enforce splitting constraints
        neighbor = self.enforce_splitting_constraints(neighbor)
        
        if modification_type == 'swap' and len(neighbor) >= 2:
            # Only swap non-split courses
            non_split_indices = [i for i, e in enumerate(neighbor) 
                               if e.course.course_id not in self.courses_requiring_splitting]
            if len(non_split_indices) >= 2:
                i, j = random.sample(non_split_indices, 2)
                neighbor[i], neighbor[j] = neighbor[j], neighbor[i]
                
        elif modification_type == 'reschedule':
            # Don't reschedule split courses' components independently
            eligible_indices = [i for i, e in enumerate(neighbor) 
                              if e.course.course_id not in self.courses_requiring_splitting]
            if eligible_indices:
                idx = random.choice(eligible_indices)
                entry = neighbor[idx]
                valid_times = []
                
                for time_slot in self.start_times:
                    temp_entry = copy.deepcopy(entry)
                    temp_entry.start_time = time_slot
                    temp_entry.end_time = self.calculate_end_time(time_slot, temp_entry.course.duration)
                    
                    conflict = False
                    for other_entry in neighbor:
                        if other_entry != entry and self.are_entries_conflicting(temp_entry, other_entry):
                            conflict = True
                            break
                    
                    if not conflict:
                        valid_times.append(time_slot)
                
                if valid_times:
                    new_time = random.choice(valid_times)
                    entry.start_time = new_time
                    entry.end_time = self.calculate_end_time(new_time, entry.course.duration)
        
        elif modification_type == 'change_venue':
            # Only change venues for non-split courses
            eligible_indices = [i for i, e in enumerate(neighbor) 
                              if e.course.course_id not in self.courses_requiring_splitting]
            if eligible_indices:
                idx = random.choice(eligible_indices)
                entry = neighbor[idx]
                
                suitable_venues = [v for v in self.venues 
                                 if v.room_type in entry.course.required_venue_types
                                 and v.capacity >= entry.course.student_count]
                
                if suitable_venues:
                    random.shuffle(suitable_venues)
                    for venue in suitable_venues:
                        temp_entry = copy.deepcopy(entry)
                        temp_entry.venue = venue
                        
                        conflict = False
                        for other_entry in neighbor:
                            if other_entry != entry and self.are_entries_conflicting(temp_entry, other_entry):
                                conflict = True
                                break
                        
                        if not conflict:
                            entry.venue = venue
                            break
        
        elif modification_type == 'split_venue':
            # Only split courses that aren't already marked for splitting
            eligible_courses = [e.course for e in neighbor 
                              if (e.course.student_count > max(v.capacity for v in self.venues 
                                                             if v.room_type in e.course.required_venue_types)
                                  and e.course.course_id not in self.courses_requiring_splitting)]
            
            if eligible_courses:
                course_to_split = random.choice(eligible_courses)
                entry_to_split = next(e for e in neighbor if e.course.course_id == course_to_split.course_id)
                
                required_types = course_to_split.required_venue_types
                suitable_venues = [v for v in self.venues 
                                 if v.room_type in required_types]
                
                if suitable_venues:
                    suitable_venues.sort(key=lambda x: -x.capacity)
                    remaining_students = course_to_split.student_count
                    new_entries = []
                    
                    # Remove original entry
                    neighbor = [e for e in neighbor if e.course.course_id != course_to_split.course_id]
                    
                    # Create new entries for each venue group
                    group_num = 1
                    while remaining_students > 0 and suitable_venues:
                        venue = suitable_venues.pop(0)
                        group_size = min(venue.capacity, remaining_students)
                        
                        new_course = copy.deepcopy(course_to_split)
                        new_course.student_count = group_size
                        
                        new_entry = TimetableEntry(
                            course=new_course,
                            venue=venue,
                            day=entry_to_split.day,
                            date=entry_to_split.date,
                            start_time=entry_to_split.start_time,
                            end_time=entry_to_split.end_time,
                            venue_group=group_num
                        )
                        new_entries.append(new_entry)
                        remaining_students -= group_size
                        group_num += 1
                    
                    if remaining_students == 0:
                        neighbor.extend(new_entries)
        
        return neighbor

    def optimize(self):
        """Run the hill climbing optimization with splitting enforcement"""
        for iteration in range(self.max_iterations):
            neighbor = self.generate_neighbor(self.current_timetable)
            neighbor = self.enforce_splitting_constraints(neighbor)  # Double-check constraints
            
            neighbor_score = self.evaluate_timetable(neighbor)
            
            if neighbor_score > self.best_score:
                self.current_timetable = neighbor
                self.best_score = neighbor_score
                self.best_timetable = copy.deepcopy(neighbor)
                
            self.history.append({
                'iteration': iteration,
                'current_score': self.evaluate_timetable(self.current_timetable),
                'best_score': self.best_score,
                'split_courses': len(self.courses_requiring_splitting)
            })
            
        # Final verification of split courses
        self.verify_split_courses()
        
        return self.best_timetable

    def verify_split_courses(self):
        """Verify all courses requiring splitting were properly divided"""
        for course_id in self.courses_requiring_splitting:
            course_entries = [e for e in self.best_timetable if e.course.course_id == course_id]
            if len(course_entries) <= 1:
                print(f"Warning: Course {course_id} required splitting but wasn't properly divided")
                
                # Emergency splitting if not properly divided
                if course_entries:
                    single_entry = course_entries[0]
                    self.best_timetable = [e for e in self.best_timetable if e.course.course_id != course_id]
                    self.best_timetable.extend(self.split_course(single_entry))
    
    def split_course(self, entry: TimetableEntry) -> List[TimetableEntry]:
        """Force split a course across multiple venues"""
        course = entry.course
        required_types = course.required_venue_types
        suitable_venues = [v for v in self.venues 
                         if v.room_type in required_types]
        
        if not suitable_venues:
            return []
            
        suitable_venues.sort(key=lambda x: -x.capacity)
        remaining_students = course.student_count
        new_entries = []
        group_num = 1
        
        while remaining_students > 0 and suitable_venues:
            venue = suitable_venues.pop(0)
            group_size = min(venue.capacity, remaining_students)
            
            new_course = copy.deepcopy(course)
            new_course.student_count = group_size
            
            new_entry = TimetableEntry(
                course=new_course,
                venue=venue,
                day=entry.day,
                date=entry.date,
                start_time=entry.start_time,
                end_time=entry.end_time,
                venue_group=group_num
            )
            new_entries.append(new_entry)
            remaining_students -= group_size
            group_num += 1
        
        return new_entries if remaining_students == 0 else []

 
class GeneticAlgorithm:
    def __init__(self, initial_timetable, timetable_generator, start_date, end_date, population_size=5, mutation_rate=0.05):
        self.initial_timetable = copy.deepcopy(initial_timetable)
        self.timetable_generator = timetable_generator
        self.start_date = start_date
        self.end_date = end_date
        self.population_size = population_size
        self.mutation_rate = mutation_rate
        self.population = self.initialize_population()
        self.conflict_log = []
        self.fitness_cache = {}
        self.student_timetables = {}  # Added to store student schedules
        self.course_student_map = defaultdict(set)
        
        # Identify combined courses to preserve them
        self.combined_courses = {}
        for entry in initial_timetable:
            if entry.is_combined and entry.is_primary:
                self.combined_courses[entry.course.course_id] = entry
                for c in entry.combined_courses:
                    self.combined_courses[c.course_id] = entry
        
        for student_id, courses in self.timetable_generator.student_course_map.items():
            for course_id in courses:
                self.course_student_map[course_id].add(student_id)
    
    def are_entries_conflicting(self, entry1, entry2):
        """Check if two timetable entries conflict with buffer time"""
        return TimetableGenerator.are_entries_conflicting(entry1, entry2, 
                                                        self.timetable_generator.student_course_map)
    
    def is_valid_timetable(self, timetable):
        """Check if timetable has no student conflicts"""
        student_schedule = defaultdict(list)
        
        for entry in timetable:
            students = set()
            if entry.is_combined:
                students.update(
                    sid for sid, courses in self.student_course_map.items()
                    if entry.course.course_id in courses or
                    any(c.course_id in courses for c in entry.combined_courses)
                )
            else:
                students.update(
                    sid for sid, courses in self.student_course_map.items()
                    if entry.course.course_id in courses
                )
            
            for student in students:
                student_schedule[student].append(entry)
        
        # Check each student's schedule for conflicts
        for student, entries in student_schedule.items():
            for i in range(len(entries)):
                for j in range(i+1, len(entries)):
                    if self.are_entries_conflicting(entries[i], entries[j]):
                        return False
        return True
    
    def evaluate_timetable(self, best_timetable: List[TimetableEntry]) -> Dict[str, Any]:
        total_conflicts = 0
        venue_utilization = []
        daily_load = defaultdict(int)
        venues_used = set()
        scheduled_courses = set()

        for i in range(len(best_timetable)):
            entry1 = best_timetable[i]
            scheduled_courses.add(entry1.course.course_id)
            daily_load[entry1.date] += 1
            venue_utilization.append(entry1.course.student_count / entry1.venue.capacity)
            venues_used.add(entry1.venue.venue_id)

            for j in range(i + 1, len(best_timetable)):
                entry2 = best_timetable[j]
                if self.are_entries_conflicting(entry1, entry2):
                    total_conflicts += 1

        avg_utilization = np.mean(venue_utilization) if venue_utilization else 0
        max_daily = max(daily_load.values(), default=0)
        num_venues = len(venues_used)
        
        # Count unscheduled courses
        all_courses = {c.course_id for c in self.timetable_generator.courses if c.student_count > 0}
        unscheduled = len(all_courses - scheduled_courses)

        return {
            'total_conflicts': total_conflicts,
            'avg_utilization': avg_utilization,
            'max_daily': max_daily,
            'num_venues': num_venues,
            'unscheduled_courses': unscheduled
        }

    def fitness(self, individual):
        # Use cached fitness if available
        individual_hash = hash(tuple((e.course.course_id, e.date, e.start_time, e.venue.venue_id) for e in individual))
        if individual_hash in self.fitness_cache:
            return self.fitness_cache[individual_hash]
            
        metrics = self.evaluate_timetable(individual)
        
        # Penalize heavily for unscheduled courses
        unscheduled_penalty = metrics['unscheduled_courses'] * 1000
        
        # Calculate fitness score
        score = (
            -metrics['total_conflicts'] * 100 
            + metrics['avg_utilization'] * 200 
            - metrics['max_daily'] * 50 
            + metrics['num_venues'] * 30
            - unscheduled_penalty
        )
        
        self.fitness_cache[individual_hash] = score
        return score

    def initialize_population(self):
        population = []
        
        # First individual is the original timetable
        population.append(copy.deepcopy(self.initial_timetable))
        
        # Create remaining individuals with variations
        for _ in range(self.population_size - 1):
            individual = self.create_random_timetable()
            population.append(individual)
            
        return population

    def create_random_timetable(self):
        # Start with combined courses from original timetable
        random_timetable = []
        combined_courses_added = set()
        
        # First add all combined courses
        for entry in self.initial_timetable:
            if entry.is_combined and entry.is_primary:
                random_timetable.append(copy.deepcopy(entry))
                combined_courses_added.add(entry.course.course_id)
                for c in entry.combined_courses:
                    combined_courses_added.add(c.course_id)
        
        # Then add non-combined courses with random scheduling
        days = self.timetable_generator.days
        start_times = self.timetable_generator.start_times
        
        existing_courses = {entry.course.course_id for entry in self.initial_timetable}
        unscheduled_courses = [
            c for c in self.timetable_generator.courses 
            if c.course_id not in existing_courses and c.student_count > 0 and c.course_id not in combined_courses_added
        ]

        current_date = self.start_date
        valid_dates = []
        while current_date <= self.end_date:
            if not self.timetable_generator.is_holiday(current_date) and \
               current_date.strftime("%A") in self.timetable_generator.days:
                valid_dates.append(current_date.strftime("%Y-%m-%d"))
            current_date += timedelta(days=1)

        for course in unscheduled_courses:
            if course.course_id in combined_courses_added:
                continue
                
            required_venue_types = course.required_venue_types
            available_venues = [
                v for v in self.timetable_generator.venues 
                if v.room_type in required_venue_types
            ]
            
            if not available_venues or not valid_dates:
                continue
                
            available_venues.sort(key=lambda x: -x.capacity)
            remaining_students = course.student_count
            venue_groups = []
            
            while remaining_students > 0 and available_venues:
                venue = available_venues[0]
                group_size = min(venue.capacity, remaining_students)
                venue_groups.append((venue, group_size))
                remaining_students -= group_size
                available_venues.remove(venue)
            
            if remaining_students > 0:
                continue
            
            # Find suitable date and time that doesn't cause conflicts
            suitable_slot_found = False
            for date in valid_dates:
                for time_slot in start_times:
                    # Check if this slot would cause conflicts
                    temp_entry = TimetableEntry(
                        course=course,
                        venue=venue_groups[0][0],  # Just check with first venue
                        day=datetime.strptime(date, "%Y-%m-%d").strftime("%A"),
                        date=date,
                        start_time=time_slot,
                        end_time=self.timetable_generator.calculate_end_time(time_slot, course.duration),
                        venue_group=1
                    )
                    
                    conflict = False
                    for existing_entry in random_timetable:
                        if self.are_entries_conflicting(temp_entry, existing_entry):
                            conflict = True
                            break
                    
                    if not conflict:
                        exam_date = date
                        exam_day = datetime.strptime(date, "%Y-%m-%d").strftime("%A")
                        start_time = time_slot
                        end_time = self.timetable_generator.calculate_end_time(start_time, course.duration)
                        suitable_slot_found = True
                        break
                
                if suitable_slot_found:
                    break
            
            if not suitable_slot_found:
                continue

            for group_num, (venue, group_size) in enumerate(venue_groups, 1):
                random_timetable.append(TimetableEntry(
                    course=course,
                    venue=venue,
                    day=exam_day,
                    date=exam_date,
                    start_time=start_time,
                    end_time=end_time,
                    venue_group=group_num
                ))

        return random_timetable

    def mutate(self, timetable):
        start_times = self.timetable_generator.start_times
        current_date = self.start_date
        valid_dates = []
        while current_date <= self.end_date:
            if not self.timetable_generator.is_holiday(current_date) and \
            current_date.strftime("%A") in self.timetable_generator.days:
                valid_dates.append(current_date.strftime("%Y-%m-%d"))
            current_date += timedelta(days=1)

        for i in range(len(timetable)):
            if random.random() < self.mutation_rate:
                entry = timetable[i]
                
                # Skip mutation for combined courses
                if entry.is_combined:
                    continue
                
                # Mutate date (30% chance)
                if random.random() < 0.3 and valid_dates:
                    new_date = random.choice(valid_dates)
                    entry.date = new_date
                    entry.day = datetime.strptime(new_date, "%Y-%m-%d").strftime("%A")
                
                # Mutate time slot (40% chance) - only to non-conflicting slots
                if random.random() < 0.4:
                    valid_times = []
                    for time_slot in start_times:
                        temp_entry = copy.deepcopy(entry)
                        temp_entry.start_time = time_slot
                        temp_entry.end_time = self.timetable_generator.calculate_end_time(
                            time_slot, temp_entry.course.duration
                        )
                        
                        conflict = False
                        for other_entry in timetable:
                            if other_entry != entry and self.are_entries_conflicting(temp_entry, other_entry):
                                conflict = True
                                break
                        
                        if not conflict:
                            valid_times.append(time_slot)
                    
                    if valid_times:
                        entry.start_time = random.choice(valid_times)
                        entry.end_time = self.timetable_generator.calculate_end_time(
                            entry.start_time, entry.course.duration
                        )
                
                # Mutate venue (30% chance) - only to compatible venues
                if random.random() < 0.3:
                    suitable_venues = [
                        v for v in self.timetable_generator.venues 
                        if v.room_type in entry.course.required_venue_types
                        and v.capacity >= entry.course.student_count
                    ]
                    if suitable_venues:
                        entry.venue = min(
                            suitable_venues,
                            key=lambda v: abs(v.capacity - entry.course.student_count))
        return timetable

    def select_parents(self):
        # Tournament selection with size 3
        tournament_size = 2
        parents = []
        
        for _ in range(2):
            participants = random.sample(self.population, tournament_size)
            winner = max(participants, key=lambda ind: self.fitness(ind))
            parents.append(winner)
            
        return parents[0], parents[1]

    def crossover(self, parent1, parent2):
        # Preserve combined courses from parent1
        child = []
        combined_courses_added = set()
        
        # First add all combined courses from parent1
        for entry in parent1:
            if entry.is_combined and entry.is_primary:
                child.append(copy.deepcopy(entry))
                combined_courses_added.add(entry.course.course_id)
                for c in entry.combined_courses:
                    combined_courses_added.add(c.course_id)
        
        # Then add non-combined courses from either parent
        parent1_courses = {entry.course.course_id for entry in parent1 if not entry.is_combined}
        parent2_courses = {entry.course.course_id for entry in parent2 if not entry.is_combined}
        
        combined_courses = parent1_courses.union(parent2_courses)
        
        for course_id in combined_courses:
            if course_id in combined_courses_added:
                continue
                
            source_parent = random.choice([parent1, parent2])
            entry = next((e for e in source_parent if e.course.course_id == course_id and not e.is_combined), None)
            if entry:
                child.append(copy.deepcopy(entry))
                
        return child

    
    def run(self, generations=2, episodes_per_generation=2):
        best_fitness = float('-inf')
        best_timetable = []
        no_improvement = 0
        max_no_improvement = 2
        
        for generation in range(generations):
            print(f"Starting generation {generation + 1}/{generations}")
             
            for episode in range(episodes_per_generation):
                new_population = []
                
                self.population.sort(key=lambda x: self.fitness(x), reverse=True)
                elite_size = max(1, int(self.population_size * 0.1))
                new_population.extend(self.population[:elite_size])
                
                while len(new_population) < self.population_size:
                    parent1, parent2 = self.select_parents()
                    child = self.crossover(parent1, parent2)
                    child = self.mutate(child)
                    new_population.append(child)
                
                self.population = new_population
                
                self.population.sort(key=lambda x: self.fitness(x), reverse=True)
                current_best_fitness = self.fitness(self.population[0])
                
                if current_best_fitness > best_fitness:
                    best_fitness = current_best_fitness
                    best_timetable = copy.deepcopy(self.population[0])
                    no_improvement = 0
                    print(f"New best fitness: {best_fitness}")
                else:
                    no_improvement += 1
                    if no_improvement >= max_no_improvement:
                        print(f"Early stopping at generation {generation + 1}")
                        break
            
            if no_improvement >= max_no_improvement:
                break
        
        # Apply hill climbing to the best timetable for local optimization
        print("Applying hill climbing optimization to best timetable...")
        hc_optimizer = HillClimbingOptimizer(
            best_timetable,
            self.timetable_generator.student_course_map,
            self.timetable_generator.venues,  # Pass the venues here
            self.timetable_generator.courses,  # Add courses parameter
            max_iterations=10
        )
        best_timetable = hc_optimizer.optimize()
         
        self.ensure_all_courses_scheduled(best_timetable)
        self.allocate_chairs_for_best(best_timetable)
        
        return best_timetable
    
 
    def ensure_all_courses_scheduled(self, timetable):
        scheduled_courses = {entry.course.course_id for entry in timetable}
        all_courses = {c.course_id for c in self.timetable_generator.courses if c.student_count > 0}
        unscheduled_courses = all_courses - scheduled_courses
        
        if not unscheduled_courses:
            return
            
        print(f"Found {len(unscheduled_courses)} unscheduled courses, attempting to schedule them...")
        
        current_date = self.start_date
        valid_dates = []
        while current_date <= self.end_date:
            if not self.timetable_generator.is_holiday(current_date) and \
            current_date.strftime("%A") in self.timetable_generator.days:
                valid_dates.append(current_date.strftime("%Y-%m-%d"))
            current_date += timedelta(days=1)
        
        # Get all venues that haven't been used yet
        used_venues = {entry.venue.venue_id for entry in timetable}
        available_venues = [v for v in self.timetable_generator.venues 
                        if v.venue_id not in used_venues]
        
        for course_id in unscheduled_courses:
            course = next((c for c in self.timetable_generator.courses if c.course_id == course_id), None)
            if not course or course.student_count == 0:
                continue
                
            required_venue_types = course.required_venue_types
            suitable_venues = sorted(
                [v for v in available_venues 
                if v.room_type in required_venue_types],
                key=lambda x: -x.capacity  # Sort by capacity descending
            )
            
            if not suitable_venues:
                print(f"No suitable venues available for course {course.course_id}")
                continue
                
            # Split students across multiple venues if needed
            remaining_students = course.student_count
            venue_groups = []
            
            while remaining_students > 0 and suitable_venues:
                venue = suitable_venues[0]
                group_size = min(venue.capacity, remaining_students)
                venue_groups.append((venue, group_size))
                remaining_students -= group_size
                suitable_venues.remove(venue)
            
            if remaining_students > 0:
                print(f"Couldn't find enough capacity for course {course.course_id}")
                continue
            
            # Find the best time slot that works for all venue groups
            best_date = None
            best_time = None
            min_conflicts = float('inf')
            
            for date in valid_dates:
                for time_slot in self.timetable_generator.start_times:
                    # Check if this time would cause conflicts
                    temp_entries = []
                    for venue, group_size in venue_groups:
                        temp_entry = TimetableEntry(
                            course=course,
                            venue=venue,
                            day=datetime.strptime(date, "%Y-%m-%d").strftime("%A"),
                            date=date,
                            start_time=time_slot,
                            end_time=self.timetable_generator.calculate_end_time(time_slot, course.duration),
                            venue_group=1
                        )
                        temp_entries.append(temp_entry)
                    
                    # Check conflicts with existing timetable
                    conflicts = 0
                    for temp_entry in temp_entries:
                        for existing_entry in timetable:
                            if self.are_entries_conflicting(temp_entry, existing_entry):
                                conflicts += 1
                                break
                    
                    if conflicts < min_conflicts:
                        min_conflicts = conflicts
                        best_date = date
                        best_time = time_slot
            
            if best_date and best_time:
                # Add all venue groups to timetable
                for group_num, (venue, group_size) in enumerate(venue_groups, 1):
                    timetable.append(TimetableEntry(
                        course=course,
                        venue=venue,
                        day=datetime.strptime(best_date, "%Y-%m-%d").strftime("%A"),
                        date=best_date,
                        start_time=best_time,
                        end_time=self.timetable_generator.calculate_end_time(best_time, course.duration),
                        venue_group=group_num
                    ))
                print(f"Scheduled course {course.course_id} across {len(venue_groups)} venues on {best_date} at {best_time}")
    
    
    def allocate_chairs_for_best(self, best_timetable):
        db = Database()
        processed_groups = set()
        
        # First pass: Handle combined courses
        for entry in best_timetable:
            if entry.is_combined and entry.is_primary:
                group_key = (entry.date, entry.start_time, entry.venue.venue_id)
                if group_key in processed_groups:
                    continue
                processed_groups.add(group_key)
                
                # Get all courses in this combined group sorted alphabetically
                group_courses = sorted([entry.course] + entry.combined_courses, 
                                    key=lambda c: c.course_id)
                
                current_chair = 1  # Start at chair 1 for first course
                course_gap = 2     # 2-chair gap between courses

                for course_index, course in enumerate(group_courses):
                    # Get students for this course sorted alphabetically
                    students = db.fetch_students_by_course(course.course_id)
                    students.sort(key=lambda s: (s['last_name'], s['first_name']))
                    
                    # Assign chairs to students
                    for student in students:
                        student_id = student['student_id']
                        if student_id not in self.student_timetables:
                            self.student_timetables[student_id] = StudentTimetable(
                                student_id=student['student_id'],
                                first_name=student['first_name'],
                                last_name=student['last_name'],
                                email=student['email'],
                                phone_number=student['phone_number'],
                                address=student['address'],
                                program_name=student['program_name'],
                                year=student['year'],
                                courses=self.timetable_generator.get_student_courses(student['student_id'])
                            )
                        
                        # Create exam entry with combined course info
                        exam_entry = TimetableEntry(
                            course=course,
                            venue=entry.venue,
                            day=entry.day,
                            date=entry.date,
                            start_time=entry.start_time,
                            end_time=entry.end_time,
                            venue_group=entry.venue_group,
                            combined_courses=[c for c in group_courses if c != course],
                            is_combined=True,
                            is_primary=(course == group_courses[0]))
                        
                        self.student_timetables[student_id].add_exam(exam_entry, current_chair)
                        current_chair += 1  # Move to next chair

                    # Add gap after course if not last in group
                    if course_index < len(group_courses) - 1:
                        current_chair += course_gap

        # Second pass: Handle split courses (non-combined courses that use multiple venues)
        split_courses_processed = set()
        for entry in best_timetable:
            if entry.is_combined or entry.course.course_id in split_courses_processed:
                continue
                
            # Find all venue groups for this course
            venue_entries = [e for e in best_timetable 
                        if e.course.course_id == entry.course.course_id]
            
            if len(venue_entries) > 1:  # This is a split course
                split_courses_processed.add(entry.course.course_id)
                
                # Get all students sorted alphabetically
                students = db.fetch_students_by_course(entry.course.course_id)
                students.sort(key=lambda s: (s['last_name'], s['first_name']))
                
                # Calculate how many students go to each venue
                total_students = len(students)
                venue_capacities = [e.venue.capacity for e in venue_entries]
                total_capacity = sum(venue_capacities)
                
                # Distribute students proportionally
                students_per_venue = [
                    min(cap, (total_students * cap) // total_capacity) 
                    for cap in venue_capacities
                ]
                remainder = total_students - sum(students_per_venue)
                
                # Distribute remaining students
                for i in range(remainder):
                    students_per_venue[i % len(venue_entries)] += 1
                
                # Assign students to venues
                student_index = 0
                for venue_entry, group_size in zip(venue_entries, students_per_venue):
                    group_students = students[student_index:student_index + group_size]
                    
                    # Assign chairs starting from 1 in each venue
                    for chair_num, student in enumerate(group_students, 1):
                        student_id = student['student_id']
                        if student_id not in self.student_timetables:
                            self.student_timetables[student_id] = StudentTimetable(
                                student_id=student['student_id'],
                                first_name=student['first_name'],
                                last_name=student['last_name'],
                                email=student['email'],
                                phone_number=student['phone_number'],
                                address=student['address'],
                                program_name=student['program_name'],
                                year=student['year'],
                                courses=self.timetable_generator.get_student_courses(student['student_id'])
                            )
                        
                        self.student_timetables[student_id].add_exam(venue_entry, chair_num)
                    
                    student_index += group_size

        # Third pass: Handle regular non-split, non-combined courses
        regular_courses_processed = set()
        for entry in best_timetable:
            if (entry.is_combined or 
                entry.course.course_id in split_courses_processed or
                entry.course.course_id in regular_courses_processed):
                continue
            
            regular_courses_processed.add(entry.course.course_id)
            
            # Get students sorted alphabetically
            students = db.fetch_students_by_course(entry.course.course_id)
            students.sort(key=lambda s: (s['last_name'], s['first_name']))
            
            # Assign chairs starting from 1
            for chair_num, student in enumerate(students, 1):
                student_id = student['student_id']
                if student_id not in self.student_timetables:
                    self.student_timetables[student_id] = StudentTimetable(
                        student_id=student['student_id'],
                        first_name=student['first_name'],
                        last_name=student['last_name'],
                        email=student['email'],
                        phone_number=student['phone_number'],
                        address=student['address'],
                        program_name=student['program_name'],
                        year=student['year'],
                        courses=self.timetable_generator.get_student_courses(student['student_id'])
                    )
                
                self.student_timetables[student_id].add_exam(entry, chair_num)

        db.close()
    

    def format_student_timetables(self):
        """Format the student timetables for API response, ensuring no duplicate courses"""
        formatted = {}
        
        for student_id, student in self.student_timetables.items():
            # Create a dictionary to ensure we only keep one entry per course
            unique_exams = {}
            
            for exam in student.exam_schedule:
                course_id = exam['course_id']
                if course_id not in unique_exams:
                    unique_exams[course_id] = exam
                else:
                    # If we find a duplicate, keep the one with the earliest date/time
                    existing = unique_exams[course_id]
                    existing_datetime = datetime.strptime(f"{existing['date']} {existing['start_time']}", "%Y-%m-%d %I:%M %p")
                    new_datetime = datetime.strptime(f"{exam['date']} {exam['start_time']}", "%Y-%m-%d %I:%M %p")
                    
                    if new_datetime < existing_datetime:
                        unique_exams[course_id] = exam
            
            formatted[student_id] = {
                "student_id": student.student_id,
                "name": f"{student.first_name} {student.last_name}",
                "program": student.program_name,
                "year": student.year,
                "exams": sorted(unique_exams.values(), key=lambda x: (x['date'], x['start_time']))
            }
        
        return formatted

def calculate_easter(year):
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 16
    h = (19 * a + b - d - g + 15) % 30
    l = (32 + 2 * e + 2 * g - h - 90) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return datetime(year, month, day)

def get_zimbabwe_holidays(year):
    """Calculate Zimbabwe holidays for a given year with proper month handling"""
    holidays = []
    
    # Fixed date holidays (month, day)
    fixed_holidays = [
        (1, 1),   # New Year's Day
        (3, 8),   # International Women's Day (fixed month to 3 for March)
        (5, 1),   # Workers' Day
        (4, 18),  # Independence Day
        (5, 25),  # Africa Day
        (12, 25), # Christmas Day
        (12, 26)  # Boxing Day
    ]
    
    try:
        # Calculate Easter
        easter_date = calculate_easter(year)
        good_friday = easter_date - timedelta(days=2)
        holy_saturday = easter_date - timedelta(days=1)
        
        # Add Easter-related holidays (don't adjust these)
        holidays.append(good_friday.strftime('%d/%m/%Y'))
        holidays.append(holy_saturday.strftime('%d/%m/%Y'))
        
        # Add Heroes' Day (first Monday of July) and day after
        july_calendar = calendar.monthcalendar(year, 7)
        first_monday_july = july_calendar[0][calendar.MONDAY] if july_calendar[0][calendar.MONDAY] != 0 else july_calendar[1][calendar.MONDAY]
        holidays.append(f"{first_monday_july:02d}/07/{year}")  # Heroes' Day
        holidays.append(f"{(first_monday_july + 1):02d}/07/{year}")  # Day after Heroes' Day
        
        # Add fixed date holidays with Sunday adjustment
        for month, day in fixed_holidays:
            try:
                date = datetime(year, month, day)
                weekday = date.weekday()
                
                # If Sunday and not Easter-related, move to Monday
                if weekday == 6 and (month, day) not in [
                    (good_friday.month, good_friday.day),
                    (holy_saturday.month, holy_saturday.day)
                ]:
                    date += timedelta(days=1)
                
                holidays.append(date.strftime('%d/%m/%Y'))
            except ValueError as e:
                print(f"Error processing holiday {month}/{day}/{year}: {str(e)}")
                continue
        
        return holidays
    
    except Exception as e:
        print(f"Error calculating holidays for year {year}: {str(e)}")
        # Fallback to basic holidays if calculation fails
        return [
            f"01/01/{year}",  # New Year's Day
            f"08/03/{year}",  # International Women's Day
            f"01/05/{year}",  # Workers' Day
            f"18/04/{year}",  # Independence Day
            f"25/05/{year}",  # Africa Day
            f"25/12/{year}",  # Christmas Day
            f"26/12/{year}"   # Boxing Day
        ]

@app.route('/api/notifications', methods=['POST'])
def add_notification():
    data = request.json
    notification = {
        "id": len(notifications) + 1,
        "message": data.get("message"),
        "type": data.get("type", "info"),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }
    notifications.append(notification)
    return jsonify(notification), 201

@app.route('/api/notifications', methods=['GET'])
def get_notifications():
    return jsonify(notifications)

@app.route('/api/notifications/clear', methods=['DELETE'])
def clear_notifications():
    notifications.clear()
    return jsonify({"message": "All notifications cleared"}), 200

@app.route('/api/set-exam-dates', methods=['POST'])
def set_exam_dates():
    global custom_start_date, custom_end_date
    data = request.json
    start_date_str = data.get('start_date')
    end_date_str = data.get('end_date')
    
    if not start_date_str or not end_date_str:
        return jsonify({"error": "Both start and end dates are required."}), 400

    try:
        custom_start_date = datetime.strptime(start_date_str, "%Y-%m-%d")
        custom_end_date = datetime.strptime(end_date_str, "%Y-%m-%d")
        
        if custom_end_date <= custom_start_date:
            return jsonify({"error": "End date must be after start date."}), 400
            
        return jsonify({
            "message": f"Exam period set from {custom_start_date.strftime('%Y-%m-%d')} to {custom_end_date.strftime('%Y-%m-%d')}",
            "start_date": custom_start_date.strftime("%Y-%m-%d"),
            "end_date": custom_end_date.strftime("%Y-%m-%d")
        }), 200
    except ValueError as e:
        return jsonify({"error": "Invalid date format. Please use 'yyyy-mm-dd'."}), 400

@app.route('/api/set-start-date', methods=['POST'])
def set_start_date():
    global custom_start_date
    data = request.json
    date_str = data.get('date')
    
    if not date_str:
        return jsonify({"error": "Date is required."}), 400

    try:
        custom_start_date = datetime.strptime(date_str, "%Y-%m-%d")
        return jsonify({
            "message": f"Start date set to {custom_start_date.strftime('%Y-%m-%d')}",
            "date": custom_start_date.strftime("%Y-%m-%d")
        }), 200
    except ValueError as e:
        return jsonify({"error": "Invalid date format. Please use 'yyyy-mm-dd'."}), 400

@app.route('/api/generate-timetable', methods=['GET'])
def api_generate_timetable():
    global custom_start_date, custom_end_date, custom_holidays
    db = None
    try:
        if custom_start_date is None or custom_end_date is None:
            return jsonify({"error": "Exam dates not set. Please call /api/set-exam-dates first."}), 400

        current_year = custom_start_date.year
        holidays = get_zimbabwe_holidays(current_year)
        holidays.extend(custom_holidays)  # Combine national and custom holidays

        db = Database()
        courses_data = db.fetch_courses()
        student_counts = db.count_students_per_course()
        courses_without_students = list(set(course['course_id'] for course in courses_data) - set(student_counts.keys()))

        venues_data = db.fetch_venues()
        instructors = {instructor['instructor_id']: f"{instructor['first_name']} {instructor['last_name']}" 
                      for instructor in db.fetch_instructors()}
        
        courses = []
        for course in courses_data:
            count_info = student_counts.get(course['course_id'], {'student_count': 0})
            if count_info['student_count'] > 0:
                courses.append(Course(
                    course_id=course['course_id'],
                    course_name=course['course_name'],
                    department=course['department'],
                    exam_type=course['exam_type'],
                    instructor_id=course['instructor_id'],
                    duration=course['duration'],
                    description=course['description'],
                    student_count=count_info['student_count']
                ))

        venues = [Venue(venue['venue_id'], venue['name'], venue['room_number'], 
                       venue['capacity'], venue['room_type']) for venue in venues_data]

        timetable_generator = TimetableGenerator(courses, venues, holidays)
        start_date = custom_start_date
        end_date = custom_end_date
        result = timetable_generator.generate_timetable(custom_start_date, custom_end_date)

        if not result.get("success"):
            db.close()
            return jsonify(result), 400

        # Prepare the timetable response with all venue groups
        formatted_timetable = []
        
        # First handle combined courses
        combined_courses_added = set()
        for entry in timetable_generator.timetable:
            if entry.is_combined and entry.is_primary:
                # Add primary course entry
                formatted_timetable.append({
                    "course_id": entry.course.course_id,
                    "course_name": entry.course.course_name,
                    "department": entry.course.department,
                    "exam_type": entry.course.exam_type,
                    "instructor_id": entry.course.instructor_id,
                    "instructor_name": instructors.get(entry.course.instructor_id, "Unknown Instructor"),
                    "duration": entry.course.duration,
                    "student_count": entry.course.student_count,
                    "venue_id": entry.venue.venue_id,
                    "venue_name": entry.venue.combined_name,
                    "venue_capacity": entry.venue.capacity,
                    "room_number": entry.venue.room_number,
                    "day": entry.day,
                    "date": entry.date,
                    "start_time": entry.start_time,
                    "end_time": entry.end_time,
                    "venue_group": entry.venue_group,
                    "scheduled": entry.course.scheduled,
                    "student_group_size": entry.course.student_count,
                    "combined_courses": [c.course_id for c in entry.combined_courses],
                    "is_combined": True,
                    "is_primary": True
                })
                combined_courses_added.add(entry.course.course_id)
                
                # Add entries for each combined course
                for combined_course in entry.combined_courses:
                    formatted_timetable.append({
                        "course_id": combined_course.course_id,
                        "course_name": combined_course.course_name,
                        "department": combined_course.department,
                        "exam_type": combined_course.exam_type,
                        "instructor_id": combined_course.instructor_id,
                        "instructor_name": instructors.get(combined_course.instructor_id, "Unknown Instructor"),
                        "duration": combined_course.duration,
                        "student_count": combined_course.student_count,
                        "venue_id": entry.venue.venue_id,
                        "venue_name": entry.venue.combined_name,
                        "venue_capacity": entry.venue.capacity,
                        "room_number": entry.venue.room_number,
                        "day": entry.day,
                        "date": entry.date,
                        "start_time": entry.start_time,
                        "end_time": entry.end_time,
                        "venue_group": entry.venue_group,
                        "scheduled": combined_course.scheduled,
                        "student_group_size": combined_course.student_count,
                        "combined_courses": [entry.course.course_id] + [c.course_id for c in entry.combined_courses if c != combined_course],
                        "is_combined": True,
                        "is_primary": False
                    })
                    combined_courses_added.add(combined_course.course_id)
        
        # Then handle non-combined courses with venue groups
        for entry in timetable_generator.timetable:
            if entry.course.course_id in combined_courses_added:
                continue
                
            # Find the group size for this venue from the course's venue_groups
            group_size = next((size for v, size in entry.course.venue_groups 
                             if v.venue_id == entry.venue.venue_id), entry.course.student_count)
            
            formatted_timetable.append({
                "course_id": entry.course.course_id,
                "course_name": entry.course.course_name,
                "department": entry.course.department,
                "exam_type": entry.course.exam_type,
                "instructor_id": entry.course.instructor_id,
                "instructor_name": instructors.get(entry.course.instructor_id, "Unknown Instructor"),
                "duration": entry.course.duration,
                "student_count": entry.course.student_count,
                "venue_id": entry.venue.venue_id,
                "venue_name": entry.venue.combined_name,
                "venue_capacity": entry.venue.capacity,
                "room_number": entry.venue.room_number,
                "day": entry.day,
                "date": entry.date,
                "start_time": entry.start_time,
                "end_time": entry.end_time,
                "venue_group": entry.venue_group,
                "scheduled": entry.course.scheduled,
                "student_group_size": group_size,
                "combined_courses": [],
                "is_combined": False,
                "is_primary": False
            })

        unscheduled_courses = []
        for course in courses:
            if not course.scheduled and course.student_count > 0:
                unscheduled_courses.append({
                    "course_id": course.course_id,
                    "course_name": course.course_name,
                    "student_count": course.student_count,
                    "issues": course.scheduling_issues if course.scheduling_issues else ["No suitable time slot found within the given constraints"]
                })
                

        db.close()
        return jsonify({
            "timetable": formatted_timetable,
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": end_date.strftime("%Y-%m-%d"),
            "unscheduled_courses": unscheduled_courses,
            "courses_without_students": courses_without_students,
            "message": "Timetable generated successfully with all venue groups",
            "diagnostics": result.get("diagnostics", {})
        })

    except Exception as e:
        if db:
            db.close()
        notification = {
            "message": f"Error generating timetable: {str(e)}",
            "type": "error"
        }
        requests.post('http://localhost:5000/api/notifications', json=notification)
        return jsonify(error=str(e)), 500

@app.route('/api/analysis', methods=['GET'])
def analysis():
    global custom_start_date
    db = None
    try:
        if custom_start_date is None:
            return jsonify({"error": "No start date set. Call /api/set-start-date first."}), 400

        db = Database()
        
        courses = db.fetch_courses()
        venues = db.fetch_venues()
        students = db.fetch_students()
        instructors = db.fetch_instructors()
        student_counts = db.count_students_per_course()
        
        total_courses = len(courses)
        total_venues = len(venues)
        total_students = len(students)
        total_instructors = len(instructors)
        
        avg_courses_per_student = 0
        if students:
            total_enrollments = sum(1 for s in students for c in [s['course_id1'], s['course_id2'], 
                                  s['course_id3'], s['course_id4'], s['course_id5']] if c is not None)
            avg_courses_per_student = total_enrollments / total_students
        
        venue_util = min(100, int((total_courses / total_venues) * 100)) if total_venues > 0 else 0
        instructor_util = min(100, int((total_courses / total_instructors) * 100)) if total_instructors > 0 else 0
        
        courses_with_counts = []
        for course in courses:
            count_info = student_counts.get(course['course_id'], {'student_count': 0})
            courses_with_counts.append({
                'course_id': course['course_id'],
                'course_name': course['course_name'],
                'department': course['department'],
                'exam_type': course['exam_type'],
                'student_count': count_info['student_count']
            })
        
        courses_with_counts.sort(key=lambda x: -x['student_count'])
        
        department_stats = defaultdict(lambda: {'courses': 0, 'students': 0})
        for course in courses_with_counts:
            department_stats[course['department']]['courses'] += 1
            department_stats[course['department']]['students'] += course['student_count']
        
        exam_type_stats = defaultdict(int)
        for course in courses:
            exam_type_stats[course['exam_type']] += 1
        
        venue_capacity_stats = {
            'under_50': sum(1 for v in venues if v['capacity'] < 50),
            '50_100': sum(1 for v in venues if 50 <= v['capacity'] < 100),
            '100_200': sum(1 for v in venues if 100 <= v['capacity'] < 200),
            'over_200': sum(1 for v in venues if v['capacity'] >= 200)
        }
        
        year_distribution = defaultdict(int)
        for student in students:
            year_distribution[student['year']] += 1
        
        program_distribution = defaultdict(int)
        for student in students:
            program_distribution[student['program_name']] += 1
        
        bar_graph_data = {
            'labels': [f"{c['course_id']}: {c['course_name']}" for c in courses_with_counts],
            'datasets': [{
                'label': 'Number of Students',
                'data': [c['student_count'] for c in courses_with_counts],
                'backgroundColor': [
                    f'rgba({random.randint(50, 200)}, {random.randint(50, 200)}, {random.randint(50, 200)}, 0.7)'
                    for _ in courses_with_counts
                ],
                'borderWidth': 1
            }]
        }
        
        department_pie_data = {
            'labels': list(department_stats.keys()),
            'datasets': [{
                'data': [dept['students'] for dept in department_stats.values()],
                'backgroundColor': [
                    f'rgba({random.randint(50, 200)}, {random.randint(50, 200)}, {random.randint(50, 200)}, 0.7)'
                    for _ in department_stats
                ]
            }]
        }
        
        exam_type_pie_data = {
            'labels': list(exam_type_stats.keys()),
            'datasets': [{
                'data': list(exam_type_stats.values()),
                'backgroundColor': [
                    'rgba(255, 99, 132, 0.7)',
                    'rgba(54, 162, 235, 0.7)',
                    'rgba(255, 206, 86, 0.7)'
                ]
            }]
        }
        
        venue_capacity_data = {
            'labels': ['Under 50', '50-100', '100-200', 'Over 200'],
            'datasets': [{
                'data': list(venue_capacity_stats.values()),
                'backgroundColor': [
                    'rgba(75, 192, 192, 0.7)',
                    'rgba(153, 102, 255, 0.7)',
                    'rgba(255, 159, 64, 0.7)',
                    'rgba(199, 199, 199, 0.7)'
                ]
            }]
        }
        
        db.close()
        
        return jsonify({
            "basicStats": {
                "totalCourses": total_courses,
                "totalVenues": total_venues,
                "totalStudents": total_students,
                "totalInstructors": total_instructors,
                "avgCoursesPerStudent": round(avg_courses_per_student, 2),
                "venueUtilization": venue_util,
                "instructorUtilization": instructor_util,
                "startDate": custom_start_date.strftime("%Y-%m-%d")
            },
            "studentDistribution": {
                "byCourse": {
                    "barGraph": bar_graph_data,
                    "topCourses": courses_with_counts[:5],
                    "leastCourses": courses_with_counts[-5:] if len(courses_with_counts) > 5 else courses_with_counts
                },
                "byDepartment": {
                    "pieChart": department_pie_data,
                    "stats": [{"department": k, **v} for k, v in department_stats.items()]
                },
                "byYear": {
                    "data": [{"year": k, "count": v} for k, v in year_distribution.items()]
                },
                "byProgram": {
                    "data": [{"program": k, "count": v} for k, v in program_distribution.items()]
                }
            },
            "examAnalysis": {
                "byType": {
                    "pieChart": exam_type_pie_data,
                    "stats": [{"type": k, "count": v} for k, v in exam_type_stats.items()]
                }
            },
            "venueAnalysis": {
                "byCapacity": {
                    "pieChart": venue_capacity_data,
                    "stats": venue_capacity_stats
                }
            },
            "explorationData": {
                "rate": random.randint(30, 100),
                "dataPoints": [random.randint(30, 100) for _ in range(7)],
                "generationLevel": min(100, int((total_courses / (total_courses + 10)) * 100))
            }
        })

    except Exception as e:
        if db:
            db.close()
        print(f"Error in analysis endpoint: {str(e)}")
        return jsonify({
            "error": "An error occurred while processing the analysis",
            "details": str(e)
        }), 500

@app.route('/api/today-exams', methods=['GET'])
def get_today_exams():
    try:
        today = datetime.now().strftime("%Y-%m-%d")
        
        timetable_response = requests.get('http://localhost:5000/api/generate-optimized-timetable')
        
        if timetable_response.status_code != 200:
            return jsonify({
                "success": False,
                "error": "Failed to fetch timetable data",
                "message": "Could not retrieve timetable information"
            }), 404
        
        timetable_data = timetable_response.json()
        
        if 'timetable' not in timetable_data:
            return jsonify({
                "success": False,
                "error": "Invalid timetable format",
                "message": "Timetable data is not in expected format"
            }), 400
        
        today_exams = [exam for exam in timetable_data['timetable'] 
                      if exam.get('date') == today]
        
        return jsonify({
            "success": True,
            "timetable": today_exams,
            "date": today,
            "count": len(today_exams),
            "message": f"Found {len(today_exams)} exams for today" if today_exams else "No exams scheduled for today",
            "start_date": timetable_data.get('start_date'),
            "end_date": timetable_data.get('end_date')
        })
        
    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e),
            "message": "Error fetching today's exams"
        }), 500


@app.route('/api/course-exams/<course_id>', methods=['GET'])
def get_course_exams(course_id):
    db = None
    try:
        timetable_response = requests.get('http://localhost:5000/api/generate-timetable')
        
        if timetable_response.status_code != 200:
            return jsonify({
                "success": False,
                "error": "Failed to fetch timetable data",
                "message": "Could not retrieve timetable information"
            }), 404
        
        timetable_data = timetable_response.json()
        
        # Find all exam entries for this course (including different venue groups)
        course_exams = []
        for entry in timetable_data['timetable']:
            if entry['course_id'] == course_id:
                course_exams.append(entry)
        
        if not course_exams:
            return jsonify({
                "success": False,
                "error": "Exam not found",
                "message": f"No exam scheduled for course {course_id}"
            }), 404
        
        db = Database()
        students = db.fetch_students_by_course(course_id)
        
        exam_details = []
        for exam in course_exams:
            exam_details.append({
                "course_id": exam['course_id'],
                "course_name": exam['course_name'],
                "exam_type": exam['exam_type'],
                "venue_id": exam.get('venue_id'),
                "venue_name": exam['venue_name'],
                "venue_capacity": exam['venue_capacity'],
                "room_number": exam['room_number'],
                "day": exam['day'],
                "date": exam['date'],
                "start_time": exam['start_time'],
                "end_time": exam['end_time'],
                "venue_group": exam.get('venue_group', 1),
                "student_group_size": exam.get('student_group_size', exam['venue_capacity']),
                "students": []
            })
        
        # Assign students to venue groups
        students.sort(key=lambda x: (x['last_name'], x['first_name']))
        total_students = len(students)
        total_groups = len(course_exams)
        students_per_group = total_students // total_groups
        remainder = total_students % total_groups
        
        student_index = 0
        for i, exam in enumerate(exam_details):
            # Calculate how many students this group should get
            num_students = students_per_group + (1 if i < remainder else 0)
            group_students = students[student_index : student_index + num_students]
            
            for j, student in enumerate(group_students, 1):
                exam['students'].append({
                    "student_id": student['student_id'],
                    "first_name": student['first_name'],
                    "last_name": student['last_name'],
                    "email": student['email'],
                    "phone_number": student['phone_number'],
                    "address": student['address'],
                    "program_name": student['program_name'],
                    "year": student['year'],
                    "chair_number": j
                })
            
            student_index += num_students
        
        db.close()
        return jsonify({
            "success": True,
            "exam_details": exam_details,
            "message": f"Found exam details for course {course_id}"
        })
        
    except Exception as e:
        if db:
            db.close()
        return jsonify({
            "success": False,
            "error": str(e),
            "message": "Error fetching exam details"
        }), 500





@app.route('/api/allocate-chairs', methods=['GET'])
def allocate_chairs():
    global custom_start_date
    db = None
    try:
        if custom_start_date is None:
            return jsonify({"error": "No start date set. Please call /api/set-start-date first."}), 400

        course_id = request.args.get('course_id')
        if not course_id:
            return jsonify(error="Course ID is required"), 400

        db = Database(host='localhost', user='root', password='', database='bigdata1')

        query = """
        SELECT COUNT(DISTINCT student_id) 
        FROM students
        WHERE course_id1 = %s OR course_id2 = %s OR 
              course_id3 = %s OR course_id4 = %s OR course_id5 = %s
        """
        db.cursor.execute(query, (course_id, course_id, course_id, course_id, course_id))
        student_count = db.cursor.fetchone()[0]

        if student_count == 0:
            db.close()
            return jsonify({
                "error": f"No students registered for course {course_id}",
                "student_count": 0
            }), 400

        # Get all venues for this course (multiple venue groups)
        query = """
        SELECT v.venue_id, v.name, v.room_number, v.capacity, v.room_type
        FROM courses c
        JOIN venues v ON c.venue_id = v.venue_id
        WHERE c.course_id = %s
        """
        db.cursor.execute(query, (course_id,))
        venues = [Venue(row['venue_id'], row['name'], row['room_number'], 
                 row['capacity'], row['room_type']) for row in db.cursor.fetchall()]

        if not venues:
            db.close()
            return jsonify(error="No venues found for this course"), 404

        # Get all students for this course
        query = """
        SELECT DISTINCT student_id, first_name, last_name, email, 
               phone_number, address, program_name, year
        FROM students
        WHERE course_id1 = %s OR course_id2 = %s OR 
              course_id3 = %s OR course_id4 = %s OR course_id5 = %s
        ORDER BY last_name ASC
        """
        db.cursor.execute(query, (course_id, course_id, course_id, course_id, course_id))
        students = db.cursor.fetchall()

        # Calculate how many students should go to each venue
        total_venues = len(venues)
        students_per_venue = student_count // total_venues
        remainder = student_count % total_venues

        allocated_students = []
        student_index = 0
        
        for i, venue in enumerate(venues):
            # Calculate how many students this venue should get
            num_students = students_per_venue + (1 if i < remainder else 0)
            venue_students = students[student_index : student_index + num_students]
            
            for j, student in enumerate(venue_students, 1):
                allocated_students.append({
                    "student_id": student['student_id'],
                    "first_name": student['first_name'],
                    "last_name": student['last_name'],
                    "email": student['email'],
                    "phone_number": student['phone_number'],
                    "address": student['address'],
                    "program_name": student['program_name'],
                    "year": student['year'],
                    "course_id": course_id,
                    "exam_date": custom_start_date.strftime("%Y-%m-%d"),
                    "venue_id": venue.venue_id,
                    "venue_name": venue.combined_name,
                    "chair_number": j
                })
            
            student_index += num_students

        db.close()
        return jsonify({
            "students": allocated_students,
            "student_count": student_count,
            "venue_count": total_venues,
            "exam_date": custom_start_date.strftime("%Y-%m-%d")
        })

    except Exception as e:
        if db:
            db.close()
        notification = {
            "message": f"Error allocating chairs: {str(e)}",
            "type": "error"
        }
        requests.post('http://localhost:5000/api/notifications', json=notification)
        return jsonify({"error": str(e)}), 500
    
@app.route('/api/holidays', methods=['GET', 'POST', 'DELETE'])
def manage_holidays():
    global custom_holidays
    try:
        if request.method == 'GET':
            # Return both national holidays and custom holidays
            year = datetime.now().year
            national_holidays = get_zimbabwe_holidays(year)
            return jsonify({
                "national_holidays": national_holidays,
                "custom_holidays": list(custom_holidays) if custom_holidays else []
            })
        
        elif request.method == 'POST':
            data = request.json
            date_str = data.get('date')  # This is where date_str should be defined
            if not date_str:
                return jsonify({"error": "Date is required"}), 400
                
            try:
                # Validate and format the date string
                date = datetime.strptime(date_str, "%d/%m/%Y").strftime("%d/%m/%Y")
                if not custom_holidays:
                    custom_holidays = set()
                custom_holidays.add(date)
                return jsonify({"message": f"Holiday added: {date}", "holidays": list(custom_holidays)}), 201
            except ValueError:
                return jsonify({"error": "Invalid date format. Use DD/MM/YYYY"}), 400
        
        elif request.method == 'DELETE':
            data = request.json
            date_str = data.get('date')  # This is where date_str should be defined
            if not date_str:
                return jsonify({"error": "Date is required"}), 400
                
            try:
                date = datetime.strptime(date_str, "%d/%m/%Y").strftime("%d/%m/%Y")
                if custom_holidays and date in custom_holidays:
                    custom_holidays.remove(date)
                    return jsonify({"message": f"Holiday removed: {date}", "holidays": list(custom_holidays)})
                return jsonify({"error": "Date not found in custom holidays"}), 404
            except ValueError:
                return jsonify({"error": "Invalid date format. Use DD/MM/YYYY"}), 400
    
    except Exception as e:
        return jsonify({"error": str(e)}), 500
@app.route('/api/instructor-availability', methods=['GET', 'POST'])
def instructor_availability():
    db = None
    try:
        db = Database()
        
        if request.method == 'GET':
            # Get all instructor unavailability records
            db.cursor.execute("""
                SELECT ia.id, ia.instructor_id, i.first_name, i.last_name, 
                       ia.unavailable_date, ia.reason
                FROM instructor_availability ia
                JOIN instructors i ON ia.instructor_id = i.instructor_id
                ORDER BY ia.unavailable_date
            """)
            records = db.cursor.fetchall()
            return jsonify(records)
        
        elif request.method == 'POST':
            # Add new unavailability record
            data = request.json
            instructor_id = data.get('instructor_id')
            date_str = data.get('unavailable_date')
            reason = data.get('reason', '')
            
            if not instructor_id or not date_str:
                return jsonify({"error": "Instructor ID and date are required"}), 400
                
            try:
                # Validate instructor exists
                db.cursor.execute("SELECT instructor_id FROM instructors WHERE instructor_id = %s", (instructor_id,))
                if not db.cursor.fetchone():
                    return jsonify({"error": "Instructor not found"}), 404
                
                date = datetime.strptime(date_str, "%Y-%m-%d").date()
                
                # Check for duplicate entry
                db.cursor.execute("""
                    SELECT id FROM instructor_availability 
                    WHERE instructor_id = %s AND unavailable_date = %s
                """, (instructor_id, date))
                if db.cursor.fetchone():
                    return jsonify({"error": "Unavailability record already exists for this date"}), 400
                
                # Insert record
                db.cursor.execute("""
                    INSERT INTO instructor_availability 
                    (instructor_id, unavailable_date, reason)
                    VALUES (%s, %s, %s)
                """, (instructor_id, date, reason))
                db.connection.commit()
                
                return jsonify({
                    "message": "Unavailability record added",
                    "id": db.cursor.lastrowid
                }), 201
                
            except ValueError:
                return jsonify({"error": "Invalid date format. Use YYYY-MM-DD"}), 400
    
    except Exception as e:
        if db:
            db.connection.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        if db:
            db.close()
            
@app.route('/api/instructor-availability/<int:id>', methods=['DELETE'])
def delete_instructor_availability(id):
    db = None
    try:
        db = Database()
        db.cursor.execute("DELETE FROM instructor_availability WHERE id = %s", (id,))
        if db.cursor.rowcount == 0:
            return jsonify({"error": "Record not found"}), 404
        db.connection.commit()
        return jsonify({"message": "Record deleted"})
    except Exception as e:
        if db:
            db.connection.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        if db:
            db.close()  
            
            
@app.route('/api/generate-optimized-timetable', methods=['GET'])
def generate_optimized_timetable():
    global custom_start_date, timetable_cache
    db = None
    try:
        if custom_start_date is None:
            return jsonify({"error": "No start date set. Call /api/set-start-date first."}), 400

        # Get optional instructor_id parameter
        instructor_id = request.args.get('instructor_id')
        
        db = Database()
        courses_data = db.fetch_courses()
        student_counts = db.count_students_per_course()
        
        courses = []
        for course in courses_data:
            count_info = student_counts.get(course['course_id'], {'student_count': 0})
            if count_info['student_count'] > 0:
                courses.append(Course(
                    course_id=course['course_id'],
                    course_name=course['course_name'],
                    department=course['department'],
                    exam_type=course['exam_type'],
                    instructor_id=course['instructor_id'],
                    duration=course['duration'],
                    description=course['description'],
                    student_count=count_info['student_count']
                ))

        venues_data = db.fetch_venues()
        venues = [Venue(v['venue_id'], v['name'], v['room_number'], 
                 v['capacity'], v['room_type']) for v in venues_data]

        holidays = get_zimbabwe_holidays(custom_start_date.year)
        timetable_generator = TimetableGenerator(courses, venues, holidays)
        start_date = custom_start_date
        end_date = start_date + timedelta(days=7)

        result = timetable_generator.generate_timetable(start_date, end_date)
        initial_timetable = timetable_generator.timetable
        
        # Create sets to track different types of courses
        combined_course_ids = set()
        split_course_ids = set()
        regular_course_ids = set()
        
        # Identify combined courses and split courses
        for entry in initial_timetable:
            if entry.is_combined and entry.is_primary:
                combined_course_ids.add(entry.course.course_id)
                for c in entry.combined_courses:
                    combined_course_ids.add(c.course_id)
            elif len([e for e in initial_timetable if e.course.course_id == entry.course.course_id]) > 1:
                split_course_ids.add(entry.course.course_id)
            else:
                regular_course_ids.add(entry.course.course_id)

        # Run genetic algorithm with constraints to preserve combined and split courses
        ga = GeneticAlgorithm(initial_timetable, timetable_generator, start_date, end_date)
        best_timetable = ga.run(generations=10)

        # Format the optimized timetable with proper handling of all course types
        formatted_timetable = []
        instructors = {instructor['instructor_id']: f"{instructor['first_name']} {instructor['last_name']}" 
                      for instructor in db.fetch_instructors()}

        # 1. First add all combined courses exactly as they were in initial timetable
        for entry in initial_timetable:
            if entry.is_combined and entry.is_primary:
                # Add primary course entry
                formatted_timetable.append({
                    "course_id": entry.course.course_id,
                    "course_name": entry.course.course_name,
                    "department": entry.course.department,
                    "exam_type": entry.course.exam_type,
                    "instructor_id": entry.course.instructor_id,
                    "instructor_name": instructors.get(entry.course.instructor_id, "Unknown"),
                    "duration": entry.course.duration,
                    "student_count": entry.course.student_count,
                    "venue_id": entry.venue.venue_id,
                    "venue_name": entry.venue.combined_name,
                    "venue_capacity": entry.venue.capacity,
                    "room_number": entry.venue.room_number,
                    "day": entry.day,
                    "date": entry.date,
                    "start_time": entry.start_time,
                    "end_time": entry.end_time,
                    "venue_group": entry.venue_group,
                    "student_group_size": entry.course.student_count,
                    "combined_courses": [c.course_id for c in entry.combined_courses],
                    "is_combined": True,
                    "is_primary": True,
                    "optimization_note": "Preserved combined course from initial timetable"
                })
                
                # Add entries for each combined course
                for combined_course in entry.combined_courses:
                    formatted_timetable.append({
                        "course_id": combined_course.course_id,
                        "course_name": combined_course.course_name,
                        "department": combined_course.department,
                        "exam_type": combined_course.exam_type,
                        "instructor_id": combined_course.instructor_id,
                        "instructor_name": instructors.get(combined_course.instructor_id, "Unknown"),
                        "duration": combined_course.duration,
                        "student_count": combined_course.student_count,
                        "venue_id": entry.venue.venue_id,
                        "venue_name": entry.venue.combined_name,
                        "venue_capacity": entry.venue.capacity,
                        "room_number": entry.venue.room_number,
                        "day": entry.day,
                        "date": entry.date,
                        "start_time": entry.start_time,
                        "end_time": entry.end_time,
                        "venue_group": entry.venue_group,
                        "student_group_size": combined_course.student_count,
                        "combined_courses": [entry.course.course_id] + [c.course_id for c in entry.combined_courses if c != combined_course],
                        "is_combined": True,
                        "is_primary": False,
                        "optimization_note": "Preserved combined course from initial timetable"
                    })

        # 2. Handle split courses (courses divided across multiple venues)
        for course_id in split_course_ids:
            # Get all entries for this split course from best timetable
            split_entries = [e for e in best_timetable if e.course.course_id == course_id]
            
            if not split_entries:
                continue
                
            # Calculate total students across all venues
            total_students = sum(e.course.student_count for e in split_entries)
            
            # Get course details from first entry (same for all)
            first_entry = split_entries[0]
            course = first_entry.course
            
            # Add each venue group with proper student distribution
            for entry in split_entries:
                # Find how many students are in this venue group
                group_size = entry.course.student_count
                
                formatted_timetable.append({
                    "course_id": course.course_id,
                    "course_name": course.course_name,
                    "department": course.department,
                    "exam_type": course.exam_type,
                    "instructor_id": course.instructor_id,
                    "instructor_name": instructors.get(course.instructor_id, "Unknown"),
                    "duration": course.duration,
                    "student_count": total_students,  # Show total course enrollment
                    "venue_id": entry.venue.venue_id,
                    "venue_name": entry.venue.combined_name,
                    "venue_capacity": entry.venue.capacity,
                    "room_number": entry.venue.room_number,
                    "day": entry.day,
                    "date": entry.date,
                    "start_time": entry.start_time,
                    "end_time": entry.end_time,
                    "venue_group": entry.venue_group,
                    "student_group_size": group_size,  # Show actual students in this venue
                    "combined_courses": [],
                    "is_combined": False,
                    "is_split": True,
                    "split_group": f"{entry.venue_group}/{len(split_entries)}",
                    "optimization_note": f"Split course - Group {entry.venue_group} of {len(split_entries)}"
                })

        # 3. Add regular non-combined, non-split courses from the best timetable
        for entry in best_timetable:
            if (entry.course.course_id in combined_course_ids or 
                entry.course.course_id in split_course_ids):
                continue  # Skip already processed courses
                
            formatted_timetable.append({
                "course_id": entry.course.course_id,
                "course_name": entry.course.course_name,
                "department": entry.course.department,
                "exam_type": entry.course.exam_type,
                "instructor_id": entry.course.instructor_id,
                "instructor_name": instructors.get(entry.course.instructor_id, "Unknown"),
                "duration": entry.course.duration,
                "student_count": entry.course.student_count,
                "venue_id": entry.venue.venue_id,
                "venue_name": entry.venue.combined_name,
                "venue_capacity": entry.venue.capacity,
                "room_number": entry.venue.room_number,
                "day": entry.day,
                "date": entry.date,
                "start_time": entry.start_time,
                "end_time": entry.end_time,
                "venue_group": 1,  # Single group for non-split courses
                "student_group_size": entry.course.student_count,
                "combined_courses": [],
                "is_combined": False,
                "is_split": False,
                "optimization_note": "Optimized by genetic algorithm"
            })

        # Generate student timetables with proper handling of all course types
        ga.allocate_chairs_for_best(best_timetable)
        student_timetables_data = {}
        
        # Create a mapping of course_id to course details from formatted_timetable
        course_details_map = {course['course_id']: course for course in formatted_timetable}
        
        for student_id, student in ga.student_timetables.items():
            student_exams = []
            for exam in student.exam_schedule:
                # Get basic course details from the map
                course_details = course_details_map.get(exam['course_id'], {})
                
                # Create exam entry with all necessary info
                student_exam = {
                    "course_id": exam['course_id'],
                    "course_name": course_details.get('course_name', exam['course_name']),
                    "exam_type": course_details.get('exam_type', exam['exam_type']),
                    "venue": exam['venue'],
                    "room_number": exam['room_number'],
                    "day": exam['day'],
                    "date": exam['date'],
                    "start_time": exam['start_time'],
                    "end_time": exam['end_time'],
                    "chair_number": exam['chair_number'],
                    "venue_group": exam['venue_group'],
                    "combined_courses": exam['combined_courses'],
                    "is_combined": course_details.get('is_combined', False),
                    "is_split": course_details.get('is_split', False),
                    "split_group": course_details.get('split_group', '')
                }
                student_exams.append(student_exam)
            
            student_timetables_data[student_id] = {
                "student_id": student.student_id,
                "name": f"{student.first_name} {student.last_name}",
                "program": student.program_name,
                "year": student.year,
                "exams": sorted(student_exams, key=lambda x: (x['date'], x['start_time']))
            }

        # Calculate optimization metrics
        initial_metrics = ga.evaluate_timetable(initial_timetable)
        final_metrics = ga.evaluate_timetable(best_timetable)
        
        optimization_metrics = {
            "initial_conflicts": initial_metrics['total_conflicts'],
            "final_conflicts": final_metrics['total_conflicts'],
            "conflict_reduction": initial_metrics['total_conflicts'] - final_metrics['total_conflicts'],
            "avg_utilization_improvement": f"{(final_metrics['avg_utilization'] - initial_metrics['avg_utilization']) * 100:.1f}%",
            "venues_used": final_metrics['num_venues'],
            "unscheduled_courses": final_metrics['unscheduled_courses'],
            "combined_courses_count": len(combined_course_ids),
            "split_courses_count": len(split_course_ids)
        }

        # Create instructor timetable if instructor_id is provided
        instructor_timetable = []
        if instructor_id:
            instructor_name = instructors.get(int(instructor_id), "Unknown Instructor")
            instructor_timetable = [
                exam for exam in formatted_timetable 
                if str(exam['instructor_id']) == str(instructor_id)
            ]
            
            # Sort by date and time
            instructor_timetable.sort(key=lambda x: (x['date'], x['start_time']))

        db.close()
        timetable_cache = {
            "data": formatted_timetable,
            "timestamp": datetime.now()
        }
        
        response_data = {
            "success": True,
            "timetable": formatted_timetable,
            "student_timetables": student_timetables_data,
            "optimization_metrics": optimization_metrics,
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": end_date.strftime("%Y-%m-%d"),
            "course_types": {
                "combined": len(combined_course_ids),
                "split": len(split_course_ids),
                "regular": len(regular_course_ids)
            },
            "message": "Optimized timetable generated with proper handling of all course types",
            "cached": True
        }
           
        # Add instructor timetable if requested
        if instructor_id:
            response_data["instructor_timetable"] = {
                "instructor_id": instructor_id,
                "instructor_name": instructor_name,
                "exams": instructor_timetable,
                "exam_count": len(instructor_timetable)
            }
        
        return jsonify(response_data)
        
    except Exception as e:
        if db:
            db.close()
        return jsonify({
            "success": False,
            "error": str(e),
            "message": "Error during timetable optimization",
            "traceback": traceback.format_exc()
        }), 500  


@app.route('/api/save-student-timetable', methods=['POST'])
def save_student_timetable():
    db = None
    try:
        data = request.json
        student_timetables = data.get('student_timetables', [])
        
        if not student_timetables:
            return jsonify({"success": False, "error": "No student timetables provided"}), 400

        db = Database()
        
        # First clear existing timetable data
        db.cursor.execute("DELETE FROM student_timetable")
        db.cursor.execute("DELETE FROM student_examsid")
        
        # Insert new timetable data
        for student in student_timetables:
            # Save basic student timetable info
            db.cursor.execute("""
                INSERT INTO student_timetable 
                (student_id, first_name, last_name, email, phone_number, 
                 program_name, year, last_updated)
                VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                ON DUPLICATE KEY UPDATE
                first_name = VALUES(first_name),
                last_name = VALUES(last_name),
                email = VALUES(email),
                phone_number = VALUES(phone_number),
                program_name = VALUES(program_name),
                year = VALUES(year),
                last_updated = NOW()
            """, (
                student['student_id'],
                student.get('first_name', ''),
                student.get('last_name', ''),
                student.get('email', ''),
                student.get('phone_number', ''),
                student.get('program_name', ''),
                student.get('year', '')
            ))
            
            # Save each exam for the student
            for exam in student.get('exams', []):
                db.cursor.execute("""
                    INSERT INTO student_examsid
                    (student_id, course_id, course_name, exam_type, 
                     venue_name, room_number, exam_date, day, 
                     start_time, end_time, chair_number, venue_group)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    student['student_id'],
                    exam['course_id'],
                    exam['course_name'],
                    exam['exam_type'],
                    exam['venue'],
                    exam.get('room_number', ''),
                    exam['date'],
                    exam['day'],
                    exam['start_time'],
                    exam['end_time'],
                    exam.get('chair_number', 0),
                    exam.get('venue_group', 1)
                ))
        
        db.connection.commit()
        return jsonify({
            "success": True,
            "message": f"Saved {len(student_timetables)} student timetable",
            "students_saved": len(student_timetables),
            "exams_saved": sum(len(s.get('exams', [])) for s in student_timetables)
        })
        
    except Exception as e:
        if db:
            db.connection.rollback()
        return jsonify({
            "success": False,
            "error": str(e),
            "message": "Failed to save student timetables"
        }), 500
    finally:
        if db:
            db.close()
        
def send_email(recipient, subject, body):
    try:
        # Email configuration - replace with your actual SMTP details
        sender_email = "cmwanandimai10@gmail.com"
        sender_password = "mljl kekf gjee lqmh"  # Use an app-specific password for security
        
        # Create message
        msg = MIMEText(body)
        msg['Subject'] = subject
        msg['From'] = sender_email
        msg['To'] = recipient

        # Send email
        with smtplib.SMTP('smtp.gmail.com', 587) as server:  # Using Gmail SMTP
            server.starttls()
            server.login(sender_email, sender_password)
            server.sendmail(sender_email, recipient, msg.as_string())
        return True
    except Exception as e:
        print(f"Error sending email to {recipient}: {str(e)}")
        return False

@app.route('/api/send-student-timetables', methods=['POST'])
def send_student_timetables():
    db = None
    try:
        # Get the existing timetable data from the request body
        data = request.json
        if not data or 'students' not in data:
            return jsonify({
                "success": False,
                "error": "Student timetable data is required in the request body"
            }), 400

        student_timetables = data['students']
        if not student_timetables:
            return jsonify({
                "success": False,
                "error": "No student timetables provided"
            }), 400

        db = Database()
        
        # Prepare email statistics
        stats = {
            "total_students": len(student_timetables),
            "emails_sent": 0,
            "emails_failed": 0,
            "failed_details": []
        }

        # Send emails to each student
        for student_data in student_timetables:
            student_id = student_data['student_id']
            try:
                # Get student email from database
                query = "SELECT email FROM students WHERE student_id = %s"
                db.cursor.execute(query, (student_id,))
                student = db.cursor.fetchone()
                
                if not student or not student['email']:
                    stats['emails_failed'] += 1
                    stats['failed_details'].append({
                        "student_id": student_id,
                        "error": "No email address found"
                    })
                    continue
                
                # Format email
                subject = f"Exam Timetable - {student_data['name']}"
                
                table = PrettyTable()
                table.field_names = ["Date", "Day", "Time", "Course", "Venue", "Chair"]
                table.align = "l"
                
                for exam in student_data['exams']:
                    table.add_row([
                        exam['date'],
                        exam['day'],
                        f"{exam['start_time']} - {exam['end_time']}",
                        exam['course_name'],
                        f"{exam['venue']} (Room {exam['room_number']})",
                        exam['chair_number']
                    ])
                
                body = f"""Dear {student_data['name']},

Here is your personalized exam timetable:

{table}

Important Notes:
1. Please arrive at least 30 minutes before each examt
2. Bring your student ID and required stationery
3. Follow all exam regulations

If you notice any issues with your timetable, please contact the exams office immediately.

Best regards,
Examinations Office
"""
                # Send email
                if send_email(student['email'], subject, body):
                    stats['emails_sent'] += 1
                else:
                    stats['emails_failed'] += 1
                    stats['failed_details'].append({
                        "student_id": student_id,
                        "email": student['email'],
                        "error": "Email sending failed"
                    })
                    
            except Exception as e:
                stats['emails_failed'] += 1
                stats['failed_details'].append({
                    "student_id": student_id,
                    "error": str(e)
                })
        
        db.close()
        
        return jsonify({
            "success": True,
            "message": "Email sending completed",
            "stats": stats
        }), 200
        
    except Exception as e:
        if db:
            db.close()
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500
        
# Add this at the top with other global variables
timetable_cache = {
    "data": None,
    "timestamp": None
}
@app.route('/api/instructors/timetables', methods=['POST'])
def handle_instructor_timetables():
    try:
        data = request.get_json()
        if not data:
            return jsonify({"success": False, "error": "No data provided"}), 400

        # Get timetable data from request or cache
        formatted_timetable = data.get('timetable')
        instructor_ids = data.get('instructor_ids', [])
        
        if not formatted_timetable:
            return jsonify({"success": False, "error": "Timetable data is required"}), 400

        db = Database()
        instructors = db.fetch_instructors_with_email()
        
        # Filter instructors if specific IDs were requested
        if instructor_ids:
            instructors = [i for i in instructors if i['instructor_id'] in instructor_ids]

        stats = {
            "total_instructors": len(instructors),
            "emails_sent": 0,
            "emails_failed": 0,
            "failed_details": []
        }

        # Group exams by instructor
        instructor_exams = defaultdict(list)
        for entry in formatted_timetable:
            instructor_id = entry['instructor_id']
            instructor_exams[instructor_id].append(entry)

        for instructor in instructors:
            instructor_id = instructor['instructor_id']
            exams = instructor_exams.get(instructor_id, [])
            
            if not exams:
                continue

            try:
                # Format email
                subject = f"Exam Schedule - {instructor['first_name']} {instructor['last_name']}"
                body = format_instructor_email(instructor, exams)
                
                # Send email
                if send_email(instructor['email'], subject, body):
                    stats['emails_sent'] += 1
                else:
                    raise Exception("Email sending failed")
                    
            except Exception as e:
                stats['emails_failed'] += 1
                stats['failed_details'].append({
                    "instructor_id": instructor_id,
                    "name": f"{instructor['first_name']} {instructor['last_name']}",
                    "email": instructor['email'],
                    "error": str(e)
                })

        return jsonify({
            "success": True,
            "message": "Email sending completed",
            "stats": stats
        })

    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500
        
def format_instructor_email(instructor, exams):
    table = PrettyTable()
    table.field_names = ["Date", "Day", "Time", "Course", "Venue", "Type"]
    table.align = "l"
    
    for exam in sorted(exams, key=lambda x: (x['date'], x['start_time'])):
        table.add_row([
            exam['date'],
            exam['day'],
            f"{exam['start_time']} - {exam['end_time']}",
            f"{exam['course_name']} ({exam['course_id']})",
            exam['venue_name'],
            exam['exam_type']
        ])
    
    return f"""Dear {instructor['first_name']} {instructor['last_name']},

Here is your exam invigilation schedule:

{table}

Important Notes:
1. Please arrive at least 30 minutes before each exam
2. Bring your staff ID
3. Review exam regulations beforehand

Best regards,
Examinations Office
"""

def _get_instructor_timetables():
    """Helper function to get instructor timetables"""
    db = None
    try:
        db = Database()
        
        # Check if we have cached data (within last 5 minutes)
        cached_data = None
        if timetable_cache['data'] and timetable_cache['timestamp']:
            if (datetime.now() - timetable_cache['timestamp']).total_seconds() < 300:  # 5 minutes
                cached_data = timetable_cache['data']
        
        # Get timetable data from request body or cache
        if request.method == 'POST':
            data = request.json
            if not data or 'timetable' not in data:
                return jsonify({"error": "Timetable data is required"}), 400
            formatted_timetable = data['timetable']
        elif cached_data:
            formatted_timetable = cached_data
        else:
            return jsonify({
                "error": "No timetable data available. Either POST data or ensure /api/generate-optimized-timetable was called recently"
            }), 400
            
        # Get instructors with emails
        instructors = db.fetch_instructors_with_email()
        instructor_timetables = defaultdict(list)

        # Group exams by instructor
        for entry in formatted_timetable:
            instructor_id = entry['instructor_id']
            instructor_timetables[instructor_id].append(entry)

        # Prepare response
        result = []
        for instructor in instructors:
            instructor_id = instructor['instructor_id']
            if instructor_id in instructor_timetables:
                result.append({
                    'instructor_id': instructor_id,
                    'name': f"{instructor['first_name']} {instructor['last_name']}",
                    'email': instructor['email'],
                    'exams': sorted(instructor_timetables[instructor_id], 
                                key=lambda x: (x['date'], x['start_time'])),
                    'exam_count': len(instructor_timetables[instructor_id])
                })
        
        db.close()
        return jsonify({
            "success": True, 
            "instructors": result,
            "processed_at": datetime.now().isoformat(),
            "source": "POST data" if request.method == 'POST' else "cache"
        })
    
    except Exception as e:
        if db:
            db.close()
        return jsonify({
            "success": False, 
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500

def _send_instructor_timetables():
    """Helper function to send timetables to instructors"""
    db = None
    try:
        db = Database()
        
        # Check cache first
        cached_data = None
        if timetable_cache['data'] and timetable_cache['timestamp']:
            if (datetime.now() - timetable_cache['timestamp']).total_seconds() < 300:  # 5 minutes
                cached_data = timetable_cache['data']
        
        # Get the request data
        data = request.json
        if not data:
            return jsonify({"error": "Request data is required"}), 400
            
        # Get timetable from request or cache
        if 'timetable' in data:
            formatted_timetable = data['timetable']
        elif cached_data:
            formatted_timetable = cached_data
        else:
            return jsonify({
                "error": "No timetable data available. Either provide timetable in request or ensure /api/generate-optimized-timetable was called recently"
            }), 400
            
        instructor_ids = data.get('instructor_ids', [])  # Empty list means all instructors
        
        # Get instructors with emails
        instructors = db.fetch_instructors_with_email()
        instructor_timetables = defaultdict(list)

        # Group exams by instructor
        for entry in formatted_timetable:
            instructor_id = entry['instructor_id']
            instructor_timetables[instructor_id].append(entry)

        # Prepare email statistics
        stats = {
            "total_instructors": len(instructors),
            "emails_sent": 0,
            "emails_failed": 0,
            "failed_details": []
        }

        # Send emails
        for instructor in instructors:
            instructor_id = instructor['instructor_id']
            # Skip if specific instructors were requested and this isn't one of them
            if instructor_ids and instructor_id not in instructor_ids:
                continue
                
            if instructor_id in instructor_timetables:
                # Format the email
                instructor_name = f"{instructor['first_name']} {instructor['last_name']}"
                subject = f"Exam Schedule Notification - {instructor_name}"
                
                # Create pretty table for email body
                table = PrettyTable()
                table.field_names = ["Date", "Day", "Time", "Course", "Venue", "Type"]
                table.align = "l"
                
                for exam in sorted(instructor_timetables[instructor_id], 
                                 key=lambda x: (x['date'], x['start_time'])):
                    table.add_row([
                        exam['date'],
                        exam['day'],
                        f"{exam['start_time']} - {exam['end_time']}",
                        f"{exam['course_name']} ({exam['course_id']})",
                        exam['venue_name'],
                        exam['exam_type']
                    ])
                
                body = f"""Dear {instructor_name},

Here is your exam invigilation schedule:

{table}

Important Notes:
1. Please arrive at least 30 minutes before each exam
2. Bring your staff ID
3. Review exam regulations beforehand

If you notice any issues with your schedule, please contact the exams office immediately.

Best regards,
Examinations Office
"""
                # Send email
                if send_email(instructor['email'], subject, body):
                    stats['emails_sent'] += 1
                else:
                    stats['emails_failed'] += 1
                    stats['failed_details'].append({
                        "instructor_id": instructor_id,
                        "name": instructor_name,
                        "email": instructor['email'],
                        "error": "Email sending failed"
                    })
        
        db.close()
        return jsonify({
            "success": True,
            "message": "Email sending completed",
            "stats": stats,
            "sent_at": datetime.now().isoformat(),
            "source": "POST data" if 'timetable' in data else "cache"
        })
    
    except Exception as e:
        if db:
            db.close()
        return jsonify({
            "success": False, 
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500
        
if __name__ == "__main__":
    app.run(debug=True)'''
    
 
from flask import Flask, jsonify, request
from flask_cors import CORS
import mysql.connector
import random
from datetime import datetime, timedelta
import calendar
from prettytable import PrettyTable
import requests

from collections import defaultdict, deque
import copy
import time
import numpy as np
from typing import List, Dict, Any
from functools import lru_cache
import pandas as pd
import json
import pickle
import os
import traceback
import copy
import smtplib
from email.mime.text import MIMEText

app = Flask(__name__)
CORS(app)

# Global variables
notifications = []
custom_start_date = None
custom_end_date = None
timetable_cache = None
custom_holidays = set()  # Initialize custom holidays as an empty set

class Database:
    def __init__(self, host='localhost', user='root', password='', database='bigdata1'):
        self.host = host
        self.user = user
        self.password = password
        self.database = database
        self.connection = None
        self.cursor = None
        self._student_course_cache = None
        self._instructor_cache = None
        self._connect()

    def _connect(self):
        try:
            if self.connection and self.connection.is_connected():
                self.connection.close()
            
            self.connection = mysql.connector.connect(
                host=self.host,
                user=self.user,
                password=self.password,
                database=self.database,
                autocommit=True
            )
            self.cursor = self.connection.cursor(dictionary=True, buffered=True)
        except mysql.connector.Error as err:
            print(f"Error connecting to database: {err}")
            raise
    
    def _ensure_connection(self):
        try:
            if not self.connection or not self.connection.is_connected():
                self._connect()
            if not self.cursor:
                self.cursor = self.connection.cursor(dictionary=True, buffered=True)
            return True
        except mysql.connector.Error as err:
            print(f"Database connection error: {err}")
            return False

    def fetch_courses(self):
        if not self._ensure_connection():
            return []
        try:
            self.cursor.execute("SELECT course_id, course_name, department, exam_type, instructor_id, duration, description FROM courses")
            return self.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in fetch_courses: {err}")
            self._connect()
            return []

    def fetch_venues(self):
        if not self._ensure_connection():
            return []
        try:
            self.cursor.execute("SELECT venue_id, name, room_number, capacity, room_type FROM venues")
            return self.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in fetch_venues: {err}")
            self._connect()
            return []

    def fetch_students(self):
        if not self._ensure_connection():
            return []
        try:
            self.cursor.execute("""
                SELECT student_id, first_name, last_name, email, 
                       phone_number, address, program_name, year,
                       course_id1, course_id2, course_id3, course_id4, course_id5
                FROM students
                ORDER BY last_name ASC
            """)
            return self.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in fetch_students: {err}")
            self._connect()
            return []

    def count_students_per_course(self):
        if not self._ensure_connection():
            return {}
        try:
            query = """
            SELECT 
                c.course_id,
                c.course_name,
                COUNT(DISTINCT s.student_id) as student_count
            FROM courses c
            LEFT JOIN (
                SELECT student_id, course_id1 as course_id FROM students WHERE course_id1 IS NOT NULL
                UNION ALL
                SELECT student_id, course_id2 as course_id FROM students WHERE course_id2 IS NOT NULL
                UNION ALL
                SELECT student_id, course_id3 as course_id FROM students WHERE course_id3 IS NOT NULL
                UNION ALL
                SELECT student_id, course_id4 as course_id FROM students WHERE course_id4 IS NOT NULL
                UNION ALL
                SELECT student_id, course_id5 as course_id FROM students WHERE course_id5 IS NOT NULL
            ) s ON c.course_id = s.course_id
            GROUP BY c.course_id, c.course_name
            HAVING COUNT(DISTINCT s.student_id) > 0
            """
            self.cursor.execute(query)
            results = self.cursor.fetchall()
            return {row['course_id']: {'course_name': row['course_name'], 'student_count': row['student_count']} for row in results}
        except mysql.connector.Error as err:
            print(f"Database error in count_students_per_course: {err}")
            self._connect()
            return {}

    def fetch_instructors(self):
        if not self._ensure_connection():
            return []
        if self._instructor_cache is None:
            try:
                self.cursor.execute("SELECT instructor_id, first_name, last_name FROM instructors")
                self._instructor_cache = self.cursor.fetchall()
            except mysql.connector.Error as err:
                print(f"Database error in fetch_instructors: {err}")
                self._connect()
                return []
        return self._instructor_cache

    def fetch_instructors_with_email(self):
        if not self._ensure_connection():
            return []
        try:
            self.cursor.execute("""
                SELECT instructor_id, first_name, last_name, email 
                FROM instructors
                WHERE email IS NOT NULL
                ORDER BY last_name, first_name
            """)
            return self.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in fetch_instructors_with_email: {err}")
            self._connect()
            return []

    def fetch_students_by_course(self, course_id):
        if not self._ensure_connection():
            return []
        try:
            query = """
            SELECT DISTINCT student_id, first_name, last_name, email, 
                   phone_number, address, program_name, year
            FROM students
            WHERE course_id1 = %s OR course_id2 = %s OR 
                  course_id3 = %s OR course_id4 = %s OR course_id5 = %s
            ORDER BY last_name ASC
            """
            self.cursor.execute(query, (course_id, course_id, course_id, course_id, course_id))
            return self.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in fetch_students_by_course: {err}")
            self._connect()
            return []

    def fetch_venue_by_course(self, course_id):
        if not self._ensure_connection():
            return None
        try:
            query = """
            SELECT v.venue_id, v.name, v.room_number, v.capacity, v.room_type
            FROM courses c
            JOIN venues v ON c.venue_id = v.venue_id
            WHERE c.course_id = %s
            """
            self.cursor.execute(query, (course_id,))
            result = self.cursor.fetchone()
            if result:
                return Venue(result['venue_id'], result['name'], result['room_number'], 
                            result['capacity'], result['room_type'])
            return None
        except mysql.connector.Error as err:
            print(f"Database error in fetch_venue_by_course: {err}")
            self._connect()
            return None

    def precompute_student_courses(self):
        if not self._ensure_connection():
            return {}
        if self._student_course_cache is None:
            try:
                students = self.fetch_students()
                self._student_course_cache = {}
                for student in students:
                    courses = []
                    for field in ['course_id1', 'course_id2', 'course_id3', 'course_id4', 'course_id5']:
                        if field in student and student[field] is not None:
                            courses.append(student[field])
                    self._student_course_cache[student['student_id']] = courses
            except mysql.connector.Error as err:
                print(f"Database error in precompute_student_courses: {err}")
                self._connect()
                return {}
        return self._student_course_cache

    def close(self):
        try:
            if self.cursor:
                self.cursor.close()
            if self.connection and self.connection.is_connected():
                self.connection.close()
        except mysql.connector.Error as err:
            print(f"Error closing database connection: {err}")

class Course:
    # Map exam types to venue types
    EXAM_TYPE_VENUE_MAPPING = {
        'practical': ['Lab'],
        'theory': ['Lecture Hall', 'Classroom'],
        'comppractical': ['compLab'],
        'engpractical': ['engLab'],
        'medpractical': ['medLab']
    }

    # Practical exam types that should not be combined
    NON_COMBINABLE_PRACTICALS = ['comppractical', 'engpractical', 'medpractical']

    def __init__(self, course_id, course_name, department, exam_type, instructor_id, duration, description, student_count=0):
        self.course_id = course_id
        self.course_name = course_name
        self.department = department
        self.exam_type = exam_type
        self.instructor_id = instructor_id
        self.duration = duration
        self.description = description
        self.student_count = student_count
        self.venue_groups = []  # List of tuples (venue, group_size)
        self.scheduled = False
        self.scheduling_issues = []
        self.combined_with = []
        self.is_combined = False
        self.is_primary = False
        self.can_be_combined = exam_type not in self.NON_COMBINABLE_PRACTICALS

    @property
    def required_venue_types(self):
        return self.EXAM_TYPE_VENUE_MAPPING.get(self.exam_type, [])

class Venue:
    def __init__(self, venue_id, name, room_number, capacity, room_type):
        self.venue_id = venue_id
        self.name = name
        self.room_number = room_number
        self.capacity = capacity
        self.room_type = room_type
        
    @property
    def combined_name(self):
        return f"{self.name} {self.room_number}"
    
class TimetableEntry:
    def __init__(self, course, venue, day, date, start_time, end_time, 
                 venue_group=1, combined_courses=None, is_combined=None, is_primary=None):
        self.course = course
        self.venue = venue
        self.day = day
        self.date = date
        self.start_time = start_time
        self.end_time = end_time
        self.venue_group = venue_group
        self.combined_courses = combined_courses if combined_courses else []
        
        # Set is_combined based on input or combined_courses
        if is_combined is not None:
            self.is_combined = is_combined
        else:
            self.is_combined = len(self.combined_courses) > 0
            
        # Set is_primary based on input or default logic
        if is_primary is not None:
            self.is_primary = is_primary
        else:
            # Primary if it's the first course in combined group
            self.is_primary = (self.is_combined and 
                              self.course.course_id == self.combined_courses[0].course_id) if self.combined_courses else False

class StudentTimetable:
    def __init__(self, student_id, first_name, last_name, email, phone_number, 
                 address, program_name, year, courses):
        self.student_id = student_id
        self.first_name = first_name
        self.last_name = last_name
        self.email = email
        self.phone_number = phone_number
        self.address = address
        self.program_name = program_name
        self.year = year
        self.courses = courses
        self.exam_schedule = []  # This will store unique exam entries
        self.chair_allocations = {}  # Key: "courseId_venueGroup", Value: chair_number
        self.processed_courses = set()  # Track which courses we've already added

    def add_exam(self, exam_entry, chair_number):
        # Only add if we haven't processed this course for this student yet
        if exam_entry.course.course_id not in self.processed_courses:
            self.exam_schedule.append({
                'course_id': exam_entry.course.course_id,
                'course_name': exam_entry.course.course_name,
                'exam_type': exam_entry.course.exam_type,
                'venue': exam_entry.venue.combined_name,
                'room_number': exam_entry.venue.room_number,
                'day': exam_entry.day,
                'date': exam_entry.date,
                'start_time': exam_entry.start_time,
                'end_time': exam_entry.end_time,
                'chair_number': chair_number,
                'venue_group': exam_entry.venue_group,
                'combined_courses': [c.course_id for c in exam_entry.combined_courses] if exam_entry.combined_courses else []
            })
            self.processed_courses.add(exam_entry.course.course_id)
        
        # Always update chair allocations (needed for combined courses)
        key = f"{exam_entry.course.course_id}_{exam_entry.venue_group}"
        self.chair_allocations[key] = chair_number
        
class TimetableGenerator:
    BUFFER_TIME = timedelta(hours=1)  # Buffer time between exams
    
    def __init__(self, courses, venues, holidays):
        self.courses = [course for course in courses if course.student_count > 0]
        self.venues = venues
        self.timetable = []
        self.days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
        self.start_times = ["9:00 AM", "11:00 AM", "1:00 PM", "2:00 PM"]
        self.holidays = set(holidays)  # Initialize with national holidays
        self.holidays.update(custom_holidays)  # Add custom holidays
        self.db = None
        self.instructor_unavailability = self.load_instructor_unavailability()
        self.diagnostics = {
            "venue_capacity": {
                "total_required": 0,
                "total_available": sum(v.capacity for v in venues),
                "courses_not_fit": []
            },
            "student_conflicts": [],
            "missing_data": {
                "courses": [],
                "venues": []
            },
            "courses_without_students": [],
            "unscheduled_courses": []
        }
        self._student_course_map = None
        self._conflict_cache = {}

    def get_db(self):
        if self.db is None or not self.db.connection.is_connected():
            self.db = Database()
        return self.db

    def is_holiday(self, date):
        date_str = date.strftime("%d/%m/%Y")
        return date_str in self.holidays
    
    def is_conflicting(self, new_entry):
        for existing_entry in self.timetable:
            if existing_entry.course.course_id == new_entry.course.course_id:
                continue
                
            if existing_entry.day == new_entry.day:
                try:
                    existing_start = datetime.strptime(existing_entry.start_time, "%I:%M %p")
                    existing_end = existing_start + timedelta(hours=existing_entry.course.duration)
                    new_start = datetime.strptime(new_entry.start_time, "%I:%M %p")
                    new_end = new_start + timedelta(hours=new_entry.course.duration)
                        
                    existing_students = set(sid for sid, courses in self.student_course_map.items() 
                                        if existing_entry.course.course_id in courses)
                    new_students = set(sid for sid, courses in self.student_course_map.items() 
                                    if new_entry.course.course_id in courses)
                    common_students = existing_students & new_students
                    
                    if not common_students:
                        continue
                    
                    # Check if new exam overlaps with existing exam including buffer time
                    if (new_start < existing_end + self.BUFFER_TIME) and (new_end + self.BUFFER_TIME > existing_start):
                        return True
                        
                except ValueError:
                    continue
        return False

    def is_venue_available(self, venue, date, start_time, duration):
        """Check if venue is completely free during the proposed time including buffer"""
        try:
            proposed_start = datetime.strptime(start_time, "%I:%M %p")
            proposed_end = proposed_start + timedelta(hours=duration) + self.BUFFER_TIME
            
            for entry in self.timetable:
                if entry.venue.venue_id == venue.venue_id and entry.date == date:
                    existing_start = datetime.strptime(entry.start_time, "%I:%M %p")
                    existing_end = existing_start + timedelta(hours=entry.course.duration) + self.BUFFER_TIME
                    
                    # Check if proposed time overlaps with any existing exam in this venue
                    if (proposed_start < existing_end) and (proposed_end > existing_start):
                        return False
            return True
        except ValueError:
            return False
    

    def pre_validation_checks(self):
        total_required = sum(c.student_count for c in self.courses)
        total_available = sum(v.capacity for v in self.venues)
        self.diagnostics["venue_capacity"]["total_required"] = total_required
        self.diagnostics["venue_capacity"]["total_available"] = total_available
        
        for course in self.courses:
            required_venue_types = course.required_venue_types
            suitable_venues = [v for v in self.venues if v.room_type in required_venue_types]
            
            if not suitable_venues:
                issue = f"No suitable venue type found for {course.course_name} (needs {course.required_venue_types})"
                self.diagnostics["missing_data"]["venues"].append(issue)
                course.scheduling_issues.append(issue)
                continue
                
            total_suitable_capacity = sum(v.capacity for v in suitable_venues)
            max_venue_capacity = max(v.capacity for v in suitable_venues)
            
            if course.student_count > total_suitable_capacity:
                issue = f"{course.course_name} needs {course.student_count} seats but only {total_suitable_capacity} available in suitable venues"
                self.diagnostics["venue_capacity"]["courses_not_fit"].append(issue)
                course.scheduling_issues.append(issue)
        
        for course in self.courses:
            if not all([course.course_id, course.course_name, course.exam_type, course.instructor_id]):
                issue = f"Course {course.course_id} missing required data"
                self.diagnostics["missing_data"]["courses"].append(issue)
                course.scheduling_issues.append(issue)
        
        if total_required > total_available * 3:
            return False, "Insufficient venue capacity for all exams"
        
        return True, "Pre-validation checks passed"
    
    
    def is_exam_in_progress(self, venue, date, time):
        """Check if there's an exam currently in progress at this venue"""
        current_time = datetime.strptime(time, "%I:%M %p")
        for entry in self.timetable:
            if entry.venue.venue_id == venue.venue_id and entry.date == date:
                exam_start = datetime.strptime(entry.start_time, "%I:%M %p")
                exam_end = exam_start + timedelta(hours=entry.course.duration)
                if exam_start <= current_time <= exam_end:
                    return True
        return False
    
    
    def load_instructor_unavailability(self):
        db = self.get_db()
        try:
            db.cursor.execute("""
                SELECT instructor_id, unavailable_date 
                FROM instructor_availability
            """)
            records = db.cursor.fetchall()
            
            # Create a dictionary: {instructor_id: set(unavailable_dates)}
            unavailability = defaultdict(set)
            for record in records:
                unavailability[record['instructor_id']].add(record['unavailable_date'].strftime("%Y-%m-%d"))
            return unavailability
        except Exception as e:
            print(f"Error loading instructor unavailability: {str(e)}")
            return defaultdict(set)
    
    def is_instructor_available(self, instructor_id, date):
        # Check if instructor is unavailable on this date
        return date not in self.instructor_unavailability.get(instructor_id, set())
    
    def find_courses_to_combine(self, available_courses, available_venues, date=None, day=None):
        """Find groups of courses that can be scheduled together in the same venue"""
        combined_groups = []
        remaining_courses = [c for c in available_courses if c.can_be_combined]  # Only consider combinable courses
        remaining_courses.sort(key=lambda x: x.student_count)
        
        while remaining_courses:
            current_course = remaining_courses.pop(0)
            suitable_venues = [v for v in available_venues 
                            if v.room_type in current_course.required_venue_types]
            
            if not suitable_venues:
                continue
                
            combined = [current_course]
            allowed_venue_types = set(current_course.required_venue_types)
            total_students = current_course.student_count
            best_venue = None
            proposed_start_time = None  # Track the proposed start time
            
            for other_course in remaining_courses[:]:
                # Skip if this course shouldn't be combined
                if not other_course.can_be_combined:
                    continue
                    
                # 1. Check student conflicts between current group and potential new course
                conflict = False
                students_in_combined = set()
                
                # Get all students in current combined group
                for existing_course in combined:
                    students_in_combined.update(
                        sid for sid, courses in self.student_course_map.items() 
                        if existing_course.course_id in courses
                    )
                
                # Get students in potential new course
                students_in_new = set(
                    sid for sid, courses in self.student_course_map.items() 
                    if other_course.course_id in courses
                )
                
                # Check if any student would be in both groups
                if students_in_combined & students_in_new:
                    conflict = True
                
                # 2. Check if adding this course would create same-time exams for any student
                if not conflict and date and day and proposed_start_time:
                    # Get all courses this student is taking
                    for student_id in students_in_new:
                        student_courses = self.student_course_map.get(student_id, [])
                        for course_id in student_courses:
                            if course_id == other_course.course_id:
                                continue
                                
                            # Check if student has another exam at this time
                            for entry in self.timetable:
                                if entry.course.course_id == course_id and \
                                entry.date == date and \
                                entry.start_time == proposed_start_time:
                                    conflict = True
                                    break
                            if conflict:
                                break
                        if conflict:
                            break
                
                if conflict:
                    continue
                    
                # Check venue compatibility
                new_allowed = allowed_venue_types.intersection(other_course.required_venue_types)
                if not new_allowed:
                    continue
                    
                combined_students = total_students + other_course.student_count
                num_courses = len(combined) + 1  # Adding current other_course
                required_capacity = combined_students + 2 * (num_courses - 1)  # 2-chair gap between courses
                
                suitable_combined_venues = [v for v in suitable_venues 
                                        if v.room_type in new_allowed 
                                        and v.capacity >= required_capacity]
                
                if suitable_combined_venues:
                    # If date and day are provided, check time slot availability
                    if date and day:
                        longest_duration = max(c.duration for c in combined + [other_course])
                        suitable_time_slot = None
                        
                        for time_slot in self.start_times:
                            temp_entry = TimetableEntry(
                                course=current_course,
                                venue=suitable_combined_venues[0],
                                day=day,
                                date=date,
                                start_time=time_slot,
                                end_time=self.calculate_end_time(time_slot, longest_duration),
                                venue_group=1,
                                combined_courses=combined[1:] + [other_course]
                            )
                            
                            if not self.is_conflicting(temp_entry) and \
                            all(self.is_venue_available(v, date, time_slot, longest_duration) 
                                for v in suitable_combined_venues):
                                suitable_time_slot = time_slot
                                proposed_start_time = time_slot  # Set the proposed start time
                                break
                        
                        if not suitable_time_slot:
                            continue
                    
                    combined.append(other_course)
                    total_students = combined_students
                    remaining_courses.remove(other_course)
                    allowed_venue_types = new_allowed
                    best_venue = min(suitable_combined_venues, key=lambda x: x.capacity)
            
            if len(combined) > 1 and best_venue:
                longest_duration = max(c.duration for c in combined)
                combined_groups.append({
                    "courses": combined,
                    "venue": best_venue,
                    "total_students": total_students,
                    "allowed_venue_types": list(allowed_venue_types),
                    "required_capacity": required_capacity,
                    "duration": longest_duration,
                    "start_time": proposed_start_time  # Include the start time in the group info
                })
        
        return combined_groups

    def schedule_combined_courses(self, available_courses, available_venues, date, day):
        combined_groups = []
        remaining_courses = [c for c in available_courses if c.can_be_combined]  # Only combinable courses
        remaining_courses.sort(key=lambda x: x.student_count)
        
        while remaining_courses:
            current_course = remaining_courses.pop(0)
            suitable_venues = [v for v in available_venues 
                            if v.room_type in current_course.required_venue_types]
            
            if not suitable_venues:
                continue
                
            combined = [current_course]
            allowed_venue_types = set(current_course.required_venue_types)
            total_students = current_course.student_count
            best_venue = None
            
            for other_course in remaining_courses[:]:
                # Skip non-combinable courses
                if not other_course.can_be_combined:
                    continue
                    
                # Check student conflicts
                conflict = False
                for existing_course in combined:
                    students1 = set(sid for sid, courses in self.student_course_map.items() 
                                if existing_course.course_id in courses)
                    students2 = set(sid for sid, courses in self.student_course_map.items() 
                                if other_course.course_id in courses)
                    if students1 & students2:
                        conflict = True
                        break
                if conflict:
                    continue
                    
                # Check venue compatibility
                new_allowed = allowed_venue_types.intersection(other_course.required_venue_types)
                if not new_allowed:
                    continue
                    
                combined_students = total_students + other_course.student_count
                num_courses = len(combined) + 1
                required_capacity = combined_students + 2 * (num_courses - 1)  # 2-chair gap
                
                suitable_combined_venues = [v for v in suitable_venues 
                                        if v.room_type in new_allowed 
                                        and v.capacity >= required_capacity]
                
                if suitable_combined_venues:
                    # Find longest duration in the group
                    longest_duration = max(c.duration for c in combined + [other_course])
                    
                    # Find time slot that works for all venues in the group
                    suitable_time_slot = None
                    for time_slot in self.start_times:
                        # Check all venues in the group
                        all_venues_available = True
                        for venue in suitable_combined_venues:
                            if not self.is_venue_available(venue, date, time_slot, longest_duration):
                                all_venues_available = False
                                break
                        
                        if not all_venues_available:
                            continue
                            
                        # Check student conflicts
                        temp_entry = TimetableEntry(
                            course=current_course,
                            venue=suitable_combined_venues[0],
                            day=day,
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, longest_duration),
                            venue_group=1,
                            combined_courses=combined[1:] + [other_course]
                        )
                        
                        if not self.is_conflicting(temp_entry):
                            suitable_time_slot = time_slot
                            best_venue = min(suitable_combined_venues, key=lambda x: x.capacity)
                            break
                    
                    if suitable_time_slot:
                        combined.append(other_course)
                        total_students = combined_students
                        remaining_courses.remove(other_course)
                        allowed_venue_types = new_allowed
        
            if len(combined) > 1 and best_venue:
                longest_duration = max(c.duration for c in combined)
                combined_groups.append({
                    "courses": combined,
                    "venue": best_venue,
                    "total_students": total_students,
                    "allowed_venue_types": list(allowed_venue_types),
                    "required_capacity": required_capacity,
                    "duration": longest_duration  # Use longest duration for the group
                })
        
        return combined_groups

    def split_course_to_venues(self, course, available_venues):
        venue_groups = []
        remaining_students = course.student_count
        suitable_venues = sorted(
            [v for v in available_venues if v.room_type in course.required_venue_types],
            key=lambda x: -x.capacity
        )
        
        if not suitable_venues:
            return []
            
        while remaining_students > 0 and suitable_venues:
            venue = suitable_venues[0]
            group_size = min(venue.capacity, remaining_students)
            venue_groups.append((venue, group_size))
            remaining_students -= group_size
            suitable_venues.remove(venue)
        
        if remaining_students > 0:
            return []
            
        return venue_groups

    def generate_timetable(self, start_date, end_date, max_days=10):
        self.timetable = []
        current_date = start_date
        days_count = 0

        db = self.get_db()
        is_valid, validation_msg = self.pre_validation_checks()
        if not is_valid:
            db.close()
            return {
                "success": False,
                "message": validation_msg,
                "diagnostics": self.diagnostics
            }

        unscheduled_courses = [course for course in self.courses if not course.scheduled]
        sorted_courses = sorted(unscheduled_courses, key=lambda x: -x.student_count)

        while current_date <= end_date and days_count < max_days and sorted_courses:
            date_str = current_date.strftime("%Y-%m-%d")
            if not self.is_holiday(current_date) and current_date.strftime("%A") in self.days:
                day = current_date.strftime("%A")
                date = current_date.strftime("%Y-%m-%d")
                
                used_venues = {entry.venue.venue_id for entry in self.timetable 
                            if entry.date == date}
                available_venues = [v for v in self.venues 
                                if v.venue_id not in used_venues]
                
                available_courses = [c for c in sorted_courses if not c.scheduled]
                
                # 1. First schedule combined courses with strict buffer enforcement
                combined_groups = self.find_courses_to_combine(available_courses, available_venues)
                
                for group in combined_groups:
                    if not group["courses"]:
                        continue
                        
                    # Use the longest duration in the group plus buffer
                    longest_duration = max(c.duration for c in group["courses"])
                    suitable_time_slot = None
                    
                    for time_slot in self.start_times:
                        # Check venue availability with buffer time
                        venue_available = True
                        proposed_start = datetime.strptime(time_slot, "%I:%M %p")
                        proposed_end = proposed_start + timedelta(hours=longest_duration) + self.BUFFER_TIME
                        
                        # Check if venue is free during this entire period
                        for existing_entry in self.timetable:
                            if existing_entry.venue.venue_id == group["venue"].venue_id and existing_entry.date == date:
                                existing_start = datetime.strptime(existing_entry.start_time, "%I:%M %p")
                                existing_end = existing_start + timedelta(hours=existing_entry.course.duration) + self.BUFFER_TIME
                                
                                if (proposed_start < existing_end) and (proposed_end > existing_start):
                                    venue_available = False
                                    break
                        
                        if not venue_available:
                            continue
                        
                        # Check student conflicts
                        temp_entry = TimetableEntry(
                            course=group["courses"][0],
                            venue=group["venue"],
                            day=day,
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, longest_duration),
                            venue_group=1,
                            combined_courses=group["courses"][1:]
                        )
                        
                        if not self.is_conflicting(temp_entry):
                            suitable_time_slot = time_slot
                            break
                    
                    if not suitable_time_slot:
                        issue = f"No suitable time slot found for combined courses on {date}"
                        for course in group["courses"]:
                            course.scheduling_issues.append(issue)
                        continue
                    
                    start_time = suitable_time_slot
                    end_time = self.calculate_end_time(start_time, longest_duration)
                    
                    primary_course = group["courses"][0]
                    primary_course.is_combined = True
                    primary_course.is_primary = True
                    
                    new_entry = TimetableEntry(
                        course=primary_course,
                        venue=group["venue"],
                        day=day,
                        date=date,
                        start_time=start_time,
                        end_time=end_time,
                        venue_group=1,
                        combined_courses=group["courses"][1:],
                        is_combined=True,
                        is_primary=True
                    )
                    
                    for c in group["courses"][1:]:
                        c.is_combined = True
                        c.is_primary = False
                    
                    for course in group["courses"]:
                        course.scheduled = True
                        course.combined_with = [c.course_id for c in group["courses"] if c != course]
                        if course in sorted_courses:
                            sorted_courses.remove(course)
                    
                    self.timetable.append(new_entry)
                    
                    if group["venue"] in available_venues:
                        available_venues.remove(group["venue"])
                
                for course in available_courses[:]:
                    if not self.is_instructor_available(course.instructor_id, date_str):
                        course.scheduling_issues.append(
                            f"Instructor unavailable on {date_str}"
                        )
                        continue
                # 2. Schedule non-combined courses with buffer enforcement
                for course in sorted_courses[:]:
                    if course.scheduled or course.student_count == 0 or course.is_combined:
                        continue
                        
                    venue_groups = self.split_course_to_venues(course, available_venues)
                    
                    if not venue_groups:
                        issue = f"No suitable venues available on {date} for {course.course_name}"
                        course.scheduling_issues.append(issue)
                        continue
                        
                    # Find suitable time slot considering buffer time
                    suitable_time_slot = None
                    for time_slot in self.start_times:
                        # Check if all venues in the group are available
                        all_venues_available = True
                        proposed_start = datetime.strptime(time_slot, "%I:%M %p")
                        proposed_end = proposed_start + timedelta(hours=course.duration) + self.BUFFER_TIME
                        
                        for venue, _ in venue_groups:
                            # Check venue availability with buffer time
                            venue_available = True
                            for existing_entry in self.timetable:
                                if existing_entry.venue.venue_id == venue.venue_id and existing_entry.date == date:
                                    existing_start = datetime.strptime(existing_entry.start_time, "%I:%M %p")
                                    existing_end = existing_start + timedelta(hours=existing_entry.course.duration) + self.BUFFER_TIME
                                    
                                    if (proposed_start < existing_end) and (proposed_end > existing_start):
                                        venue_available = False
                                        break
                            
                            if not venue_available:
                                all_venues_available = False
                                break
                        
                        if not all_venues_available:
                            continue
                        
                        # Check student conflicts
                        temp_entry = TimetableEntry(
                            course=course,
                            venue=venue_groups[0][0],
                            day=day,
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, course.duration),
                            venue_group=1
                        )
                        
                        if not self.is_conflicting(temp_entry):
                            suitable_time_slot = time_slot
                            break
                    
                    if not suitable_time_slot:
                        issue = f"No suitable time slot found on {date} for {course.course_name}"
                        course.scheduling_issues.append(issue)
                        continue
                    
                    start_time = suitable_time_slot
                    end_time = self.calculate_end_time(start_time, course.duration)
                    
                    entries_added = []
                    for group_num, (venue, group_size) in enumerate(venue_groups, 1):
                        new_entry = TimetableEntry(
                            course=course,
                            venue=venue,
                            day=day,
                            date=date,
                            start_time=start_time,
                            end_time=end_time,
                            venue_group=group_num
                        )
                        
                        self.timetable.append(new_entry)
                        entries_added.append(new_entry)
                        course.venue_groups.append((venue, group_size))
                    
                    if len(entries_added) == len(venue_groups):
                        course.scheduled = True
                        if course in sorted_courses:
                            sorted_courses.remove(course)
                    else:
                        for entry in entries_added:
                            if entry in self.timetable:
                                self.timetable.remove(entry)
                        course.venue_groups = []
            
            current_date += timedelta(days=1)
            days_count += 1

        self.schedule_remaining_courses(start_date, end_date, 
                                    [c.course_id for c in sorted_courses])
        
        unscheduled = []
        for course in self.courses:
            if not course.scheduled and course.student_count > 0:
                unscheduled.append({
                    "course_id": course.course_id,
                    "course_name": course.course_name,
                    "student_count": course.student_count,
                    "issues": course.scheduling_issues if course.scheduling_issues else ["No suitable time slot found within the given constraints"]
                })
        
        self.diagnostics["unscheduled_courses"] = unscheduled
        
        db.close()
        return {
            "success": True,
            "message": "Timetable generated successfully",
            "unscheduled_courses": [c.course_id for c in sorted_courses],
            "diagnostics": self.diagnostics
        }

    def calculate_end_time(self, start_time, duration):
        try:
            start_hour = int(start_time.split(":")[0])
            if "PM" in start_time and start_hour != 12:
                start_hour += 12
            end_time_hour = start_hour + duration
            
            if end_time_hour >= 24:
                end_time_hour -= 24
            
            return f"{end_time_hour % 12 or 12}:00 {'PM' if end_time_hour >= 12 else 'AM'}"
        except Exception:
            return f"{int(start_time.split(':')[0]) + duration}:00 {start_time.split()[-1]}"

    def schedule_remaining_courses(self, start_date, end_date, unscheduled_course_ids):
        current_date = start_date
        remaining_courses = [c for c in self.courses 
                            if c.course_id in unscheduled_course_ids 
                            and not c.scheduled 
                            and c.student_count > 0]
        
        while current_date <= end_date and remaining_courses:
            if not self.is_holiday(current_date) and current_date.strftime("%A") in self.days:
                day = current_date.strftime("%A")
                date = current_date.strftime("%Y-%m-%d")
                
                available_venues = [v for v in self.venues]
                combined_groups = self.find_courses_to_combine(remaining_courses, available_venues)
                
                for group in combined_groups:
                    if not group["courses"]:
                        continue
                        
                    # Find suitable time slot with buffer time
                    longest_duration = max(c.duration for c in group["courses"])
                    suitable_time_slot = None
                    
                    for time_slot in self.start_times:
                        temp_entry = TimetableEntry(
                            course=group["courses"][0],
                            venue=group["venue"],
                            day=day,
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, longest_duration),
                            venue_group=1,
                            combined_courses=group["courses"][1:]
                        )
                        
                        if not self.is_conflicting(temp_entry) and \
                           self.is_venue_available(group["venue"], date, time_slot, longest_duration):
                            suitable_time_slot = time_slot
                            break
                    
                    if not suitable_time_slot:
                        issue = f"No suitable time slot found for combined courses on {date}"
                        for course in group["courses"]:
                            course.scheduling_issues.append(issue)
                        continue
                    
                    start_time = suitable_time_slot
                    duration = longest_duration
                    end_time = self.calculate_end_time(start_time, duration)
                    
                    primary_course = group["courses"][0]
                    primary_course.is_combined = True
                    primary_course.is_primary = True
                    
                    new_entry = TimetableEntry(
                        course=primary_course,
                        venue=group["venue"],
                        day=day,
                        date=date,
                        start_time=start_time,
                        end_time=end_time,
                        venue_group=1,
                        combined_courses=group["courses"][1:]
                    )
                    
                    for c in group["courses"][1:]:
                        c.is_combined = True
                        c.is_primary = False
                    
                    for course in group["courses"]:
                        course.scheduled = True
                        course.combined_with = [c.course_id for c in group["courses"] if c != course]
                        if course in remaining_courses:
                            remaining_courses.remove(course)
                    
                    self.timetable.append(new_entry)
                    
                    if group["venue"] in available_venues:
                        available_venues.remove(group["venue"])
                
                for course in remaining_courses[:]:
                    if course.scheduled or course.is_combined:
                        continue
                        
                    available_venues = [v for v in self.venues]
                    available_venues.sort(key=lambda x: -x.capacity)
                    
                    venue_groups = []
                    remaining_students = course.student_count
                    
                    while remaining_students > 0 and available_venues:
                        venue = available_venues[0]
                        group_size = min(venue.capacity, remaining_students)
                        venue_groups.append((venue, group_size))
                        remaining_students -= group_size
                        available_venues.remove(venue)
                    
                    if remaining_students > 0:
                        issue = f"Not enough capacity even after relaxing constraints (remaining students: {remaining_students})"
                        course.scheduling_issues.append(issue)
                        continue
                    
                    # Find suitable time slot with buffer time
                    suitable_time_slot = None
                    for time_slot in self.start_times:
                        temp_entry = TimetableEntry(
                            course=course,
                            venue=venue_groups[0][0],
                            day=day,
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, course.duration),
                            venue_group=1
                        )
                        
                        if not self.is_conflicting(temp_entry) and \
                           all(self.is_venue_available(venue, date, time_slot, course.duration) 
                           for venue, _ in venue_groups):
                            suitable_time_slot = time_slot
                            break
                    
                    if not suitable_time_slot:
                        issue = f"No suitable time slot found even after relaxing constraints"
                        course.scheduling_issues.append(issue)
                        continue
                    
                    start_time = suitable_time_slot
                    end_time = self.calculate_end_time(start_time, course.duration)
                    
                    entries_added = []
                    for group_num, (venue, group_size) in enumerate(venue_groups, 1):
                        new_entry = TimetableEntry(
                            course=course,
                            venue=venue,
                            day=day,
                            date=date,
                            start_time=start_time,
                            end_time=end_time,
                            venue_group=group_num
                        )
                        
                        self.timetable.append(new_entry)
                        entries_added.append(new_entry)
                        course.venue_groups.append((venue, group_size))
                    
                    if len(entries_added) == len(venue_groups):
                        course.scheduled = True
                        if course in remaining_courses:
                            remaining_courses.remove(course)
                    else:
                        for entry in entries_added:
                            if entry in self.timetable:
                                self.timetable.remove(entry)
                        course.venue_groups = []
            
            current_date += timedelta(days=1)

    @staticmethod
    def are_entries_conflicting(entry1, entry2, student_course_map):
        if entry1.course.course_id == entry2.course.course_id:
            return False
        if entry1.date != entry2.date:
            return False

        try:
            start1 = datetime.strptime(entry1.start_time, "%I:%M %p")
            end1 = start1 + timedelta(hours=entry1.course.duration) + TimetableGenerator.BUFFER_TIME
            start2 = datetime.strptime(entry2.start_time, "%I:%M %p")
            end2 = start2 + timedelta(hours=entry2.course.duration) + TimetableGenerator.BUFFER_TIME
        except ValueError:
            return False

        students1 = set(sid for sid, courses in student_course_map.items() if entry1.course.course_id in courses)
        students2 = set(sid for sid, courses in student_course_map.items() if entry2.course.course_id in courses)
        common_students = students1 & students2
        if not common_students:
            return False

        if (start1 < end2) and (start2 < end1):
            return True
        return False

    def get_student_courses(self, student_id):
        db = self.get_db()
        try:
            query = """
            SELECT c.course_id, c.course_name, c.department, c.exam_type
            FROM courses c
            WHERE c.course_id IN (
                SELECT course_id1 FROM students WHERE student_id = %s
                UNION
                SELECT course_id2 FROM students WHERE student_id = %s
                UNION
                SELECT course_id3 FROM students WHERE student_id = %s
                UNION
                SELECT course_id4 FROM students WHERE student_id = %s
                UNION
                SELECT course_id5 FROM students WHERE student_id = %s
            )
            """
            db.cursor.execute(query, (student_id, student_id, student_id, student_id, student_id))
            return db.cursor.fetchall()
        except mysql.connector.Error as err:
            print(f"Database error in get_student_courses: {err}")
            return []

    @property
    def student_course_map(self):
        if self._student_course_map is None:
            db = self.get_db()
            self._student_course_map = db.precompute_student_courses()
        return self._student_course_map



class HillClimbingOptimizer:
    def __init__(self, timetable: List[TimetableEntry], student_course_map: dict, venues: List[Venue], courses: List[Course], timetable_generator=None, max_iterations=3):
        self.original_timetable = copy.deepcopy(timetable)
        self.current_timetable = copy.deepcopy(timetable)
        self.best_timetable = copy.deepcopy(timetable)
        self.student_course_map = student_course_map
        self.venues = venues
        self.courses = courses
        self.max_iterations = max_iterations
        self.best_score = self.evaluate_timetable(self.best_timetable)
        self.history = []
        self.start_times = ["9:00 AM", "11:00 AM", "1:00 PM", "2:00 PM"]
        self.timetable_generator = timetable_generator
        self.courses_requiring_splitting = self.identify_courses_requiring_splitting()
        
        self.complexity = {
            "iterations": max_iterations,
            "courses": len(courses),
            "venues": len(venues),
            "students": len(student_course_map),
            "time_complexity": f"O(I*C²) where I={max_iterations}, C={len(courses)}",
            "space_complexity": f"O(C) where C={len(courses)}",
            "operations_estimate": max_iterations * len(courses) * len(courses)
        }
        self.available_dates = sorted(list({entry.date for entry in timetable}))
        if not self.available_dates and timetable_generator:
            # Fallback to generator's dates if no dates in timetable
            current_date = datetime.strptime(timetable_generator.start_date, "%Y-%m-%d")
            end_date = datetime.strptime(timetable_generator.end_date, "%Y-%m-%d")
            while current_date <= end_date:
                if not timetable_generator.is_holiday(current_date) and \
                   current_date.strftime("%A") in timetable_generator.days:
                    self.available_dates.append(current_date.strftime("%Y-%m-%d"))
                current_date += timedelta(days=1)

    def get_available_dates(self):
        """Return list of available dates from the timetable"""
        return self.available_dates


        
        
    def identify_courses_requiring_splitting(self):
        """Identify courses where student count exceeds largest suitable venue capacity"""
        courses_requiring_splitting = set()
        venue_capacity_by_type = defaultdict(list)
        
        # Group venues by type and collect capacities
        for venue in self.venues:
            venue_capacity_by_type[venue.room_type].append(venue.capacity)
        
        # Find max capacity for each venue type
        max_capacities = {}
        for venue_type, capacities in venue_capacity_by_type.items():
            max_capacities[venue_type] = max(capacities) if capacities else 0
        
        # Check each course in the courses list
        for course in self.courses:
            if course.course_id in courses_requiring_splitting:
                continue
                
            required_types = course.required_venue_types
            max_available = 0
            for venue_type in required_types:
                if venue_type in max_capacities:
                    max_available = max(max_available, max_capacities[venue_type])
            
            if course.student_count > max_available > 0:
                courses_requiring_splitting.add(course.course_id)
        
        return courses_requiring_splitting
    '''
        
    def enforce_splitting_constraints(self, timetable: List[TimetableEntry]) -> List[TimetableEntry]:
        """Ensure courses requiring splitting are properly divided across venues"""
        new_timetable = []
        processed_courses = set()
        
        # First process all entries for courses requiring splitting
        for course_id in self.courses_requiring_splitting:
            if course_id in processed_courses:
                continue
                
            # Find the course in our courses list instead of timetable_generator
            course = next((c for c in self.courses if c.course_id == course_id), None)
            if not course:
                continue
                
            # Find all existing entries for this course
            course_entries = [e for e in timetable if e.course.course_id == course_id]
            
            # If already properly split, keep as is
            if len(course_entries) > 1:
                new_timetable.extend(course_entries)
                processed_courses.add(course_id)
                continue
                
            # Need to split this course
            required_types = course.required_venue_types
            suitable_venues = [v for v in self.venues 
                            if v.room_type in required_types]
            
            if not suitable_venues:
                continue
                
            # Sort venues by capacity descending
            suitable_venues.sort(key=lambda x: -x.capacity)
            remaining_students = course.student_count
            venue_groups = []
            
            while remaining_students > 0 and suitable_venues:
                venue = suitable_venues.pop(0)
                group_size = min(venue.capacity, remaining_students)
                venue_groups.append((venue, group_size))
                remaining_students -= group_size
            
            if remaining_students > 0:
                continue
                
            # Create new entries for each venue group
            for group_num, (venue, group_size) in enumerate(venue_groups, 1):
                new_course = copy.deepcopy(course)
                new_course.student_count = group_size
                
                # Find best time slot that doesn't conflict with existing exams
                best_date = None
                best_time = None
                min_conflicts = float('inf')
                
                for date in self.get_available_dates():
                    for time_slot in self.start_times:
                        temp_entry = TimetableEntry(
                            course=new_course,
                            venue=venue,
                            day=datetime.strptime(date, "%Y-%m-%d").strftime("%A"),
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, new_course.duration),
                            venue_group=group_num
                        )
                        
                        # Check conflicts with existing timetable
                        conflicts = 0
                        for existing_entry in timetable + new_timetable:
                            if existing_entry.course.course_id == course_id:
                                continue
                            if self.are_entries_conflicting(temp_entry, existing_entry):
                                conflicts += 1
                        
                        if conflicts < min_conflicts:
                            min_conflicts = conflicts
                            best_date = date
                            best_time = time_slot
                
                if best_date and best_time:
                    new_entry = TimetableEntry(
                        course=new_course,
                        venue=venue,
                        day=datetime.strptime(best_date, "%Y-%m-%d").strftime("%A"),
                        date=best_date,
                        start_time=best_time,
                        end_time=self.calculate_end_time(best_time, new_course.duration),
                        venue_group=group_num
                    )
                    new_timetable.append(new_entry)
                    processed_courses.add(course_id)
        
        # Add all other entries that don't require splitting
        for entry in timetable:
            if entry.course.course_id not in self.courses_requiring_splitting:
                new_timetable.append(entry)
        
        return new_timetable
        '''
    def enforce_splitting_constraints(self, timetable: List[TimetableEntry]) -> List[TimetableEntry]:
        """Ensure courses requiring splitting are properly divided across venues"""
        new_timetable = []
        processed_courses = set()
        
        # First process all entries for courses requiring splitting
        for course_id in self.courses_requiring_splitting:
            if course_id in processed_courses:
                continue
                
            # Find the course in our courses list
            course = next((c for c in self.courses if c.course_id == course_id), None)
            if not course:
                continue
                
            # Find all existing entries for this course
            course_entries = [e for e in timetable if e.course.course_id == course_id]
            
            # If already properly split, keep as is
            if len(course_entries) > 1:
                new_timetable.extend(course_entries)
                processed_courses.add(course_id)
                continue
                
            # Need to split this course
            required_types = course.required_venue_types
            suitable_venues = [v for v in self.venues 
                            if v.room_type in required_types]
            
            if not suitable_venues:
                continue
                
            # Sort venues by capacity descending
            suitable_venues.sort(key=lambda x: -x.capacity)
            remaining_students = course.student_count
            venue_groups = []
            
            while remaining_students > 0 and suitable_venues:
                venue = suitable_venues.pop(0)
                group_size = min(venue.capacity, remaining_students)
                venue_groups.append((venue, group_size))
                remaining_students -= group_size
            
            if remaining_students > 0:
                continue
                
            # Create new entries for each venue group
            for group_num, (venue, group_size) in enumerate(venue_groups, 1):
                new_course = copy.deepcopy(course)
                new_course.student_count = group_size
                
                # Find best time slot that doesn't conflict with existing exams
                best_date = None
                best_time = None
                min_conflicts = float('inf')
                
                for date in self.get_available_dates():
                    for time_slot in self.start_times:
                        temp_entry = TimetableEntry(
                            course=new_course,
                            venue=venue,
                            day=datetime.strptime(date, "%Y-%m-%d").strftime("%A"),
                            date=date,
                            start_time=time_slot,
                            end_time=self.calculate_end_time(time_slot, new_course.duration),
                            venue_group=group_num
                        )
                        
                        # Check conflicts with existing timetable
                        conflicts = 0
                        for existing_entry in timetable + new_timetable:
                            if existing_entry.course.course_id == course_id:
                                continue
                            if self.are_entries_conflicting(temp_entry, existing_entry):
                                conflicts += 1
                        
                        if conflicts < min_conflicts:
                            min_conflicts = conflicts
                            best_date = date
                            best_time = time_slot
                
                if best_date and best_time:
                    new_entry = TimetableEntry(
                        course=new_course,
                        venue=venue,
                        day=datetime.strptime(best_date, "%Y-%m-%d").strftime("%A"),
                        date=best_date,
                        start_time=best_time,
                        end_time=self.calculate_end_time(best_time, new_course.duration),
                        venue_group=group_num
                    )
                    new_timetable.append(new_entry)
                    processed_courses.add(course_id)
        
        # Add all other entries that don't require splitting
        for entry in timetable:
            if entry.course.course_id not in self.courses_requiring_splitting:
                new_timetable.append(entry)
        
        return new_timetable
        
    
    
    def verify_split_courses(self):
        """Verify all courses requiring splitting were properly divided"""
        for course_id in self.courses_requiring_splitting:
            course_entries = [e for e in self.best_timetable if e.course.course_id == course_id]
            if len(course_entries) <= 1:
                print(f"Warning: Course {course_id} required splitting but wasn't properly divided")
                
                # Emergency splitting if not properly divided
                if course_entries:
                    single_entry = course_entries[0]
                    self.best_timetable = [e for e in self.best_timetable if e.course.course_id != course_id]
                    
                    # Force split with more aggressive approach
                    split_entries = self.force_split_course(single_entry)
                    if split_entries:
                        self.best_timetable.extend(split_entries)
                        print(f"Emergency split performed for course {course_id} into {len(split_entries)} groups")
                    else:
                        print(f"Failed to split course {course_id} - no suitable venues")

    def force_split_course(self, entry: TimetableEntry) -> List[TimetableEntry]:
        """Force split a course across any available venues"""
        course = entry.course
        required_types = course.required_venue_types
        suitable_venues = [v for v in self.venues 
                        if v.room_type in required_types]
        
        if not suitable_venues:
            return []
            
        suitable_venues.sort(key=lambda x: -x.capacity)
        remaining_students = course.student_count
        new_entries = []
        group_num = 1
        
        while remaining_students > 0 and suitable_venues:
            venue = suitable_venues.pop(0)
            group_size = min(venue.capacity, remaining_students)
            
            new_course = copy.deepcopy(course)
            new_course.student_count = group_size
            
            # Find the least conflicting time slot
            best_date = None
            best_time = None
            min_conflicts = float('inf')
            
            for date in self.get_available_dates():
                for time_slot in self.timetable_generator.start_times:
                    temp_entry = TimetableEntry(
                        course=new_course,
                        venue=venue,
                        day=datetime.strptime(date, "%Y-%m-%d").strftime("%A"),
                        date=date,
                        start_time=time_slot,
                        end_time=self.timetable_generator.calculate_end_time(time_slot, new_course.duration),
                        venue_group=group_num
                    )
                    
                    conflicts = 0
                    for existing_entry in self.best_timetable:
                        if self.are_entries_conflicting(temp_entry, existing_entry):
                            conflicts += 1
                    
                    if conflicts < min_conflicts:
                        min_conflicts = conflicts
                        best_date = date
                        best_time = time_slot
            
            if best_date and best_time:
                new_entry = TimetableEntry(
                    course=new_course,
                    venue=venue,
                    day=datetime.strptime(best_date, "%Y-%m-%d").strftime("%A"),
                    date=best_date,
                    start_time=best_time,
                    end_time=self.timetable_generator.calculate_end_time(best_time, new_course.duration),
                    venue_group=group_num
                )
                new_entries.append(new_entry)
                remaining_students -= group_size
                group_num += 1
        
        return new_entries if remaining_students == 0 else []

  
    def evaluate_timetable(self, timetable: List[TimetableEntry]) -> float:
        """Evaluate the quality of the timetable with higher scores being better"""
        conflicts = 0
        venue_utilization = []
        daily_load = defaultdict(int)
        venue_usage = defaultdict(int)
        capacity_violations = 0
        
        for i in range(len(timetable)):
            entry1 = timetable[i]
            daily_load[entry1.date] += 1
            venue_utilization.append(entry1.course.student_count / entry1.venue.capacity)
            venue_usage[entry1.venue.venue_id] += 1
            
            if entry1.course.student_count > entry1.venue.capacity:
                capacity_violations += 1
            
            for j in range(i + 1, len(timetable)):
                entry2 = timetable[j]
                if self.are_entries_conflicting(entry1, entry2):
                    conflicts += 1
        
        avg_utilization = np.mean(venue_utilization) if venue_utilization else 0
        max_daily = max(daily_load.values(), default=0)
        venue_overuse_penalty = sum(max(0, count - 3) * 50 for count in venue_usage.values())
        capacity_penalty = capacity_violations * 200
        
        score = (-conflicts * 100) + (avg_utilization * 200) - (max_daily * 50) - venue_overuse_penalty - capacity_penalty
        return score
    def are_entries_conflicting(self, entry1, entry2):
        """Check if two timetable entries conflict including buffer time and combined courses"""
        if entry1.course.course_id == entry2.course.course_id:
            return False
        if entry1.date != entry2.date:
            return False

        try:
            start1 = datetime.strptime(entry1.start_time, "%I:%M %p")
            end1 = start1 + timedelta(hours=entry1.course.duration) + TimetableGenerator.BUFFER_TIME
            start2 = datetime.strptime(entry2.start_time, "%I:%M %p")
            end2 = start2 + timedelta(hours=entry2.course.duration) + TimetableGenerator.BUFFER_TIME
        except ValueError:
            return False

        students1 = set()
        if entry1.is_combined:
            students1.update(
                sid for sid, courses in self.student_course_map.items()
                if entry1.course.course_id in courses or
                any(c.course_id in courses for c in entry1.combined_courses)
            )
        else:
            students1.update(
                sid for sid, courses in self.student_course_map.items()
                if entry1.course.course_id in courses
            )
        
        students2 = set()
        if entry2.is_combined:
            students2.update(
                sid for sid, courses in self.student_course_map.items()
                if entry2.course.course_id in courses or
                any(c.course_id in courses for c in entry2.combined_courses)
            )
        else:
            students2.update(
                sid for sid, courses in self.student_course_map.items()
                if entry2.course.course_id in courses
            )
        
        common_students = students1 & students2
        
        if not common_students:
            return False

        if (start1 < end2) and (start2 < end1):
            return True
        return False
    def calculate_end_time(self, start_time, duration):
        """Helper method to calculate end time without needing TimetableGenerator"""
        try:
            start_hour = int(start_time.split(":")[0])
            if "PM" in start_time and start_hour != 12:
                start_hour += 12
            end_time_hour = start_hour + duration
            
            if end_time_hour >= 24:
                end_time_hour -= 24
            
            return f"{end_time_hour % 12 or 12}:00 {'PM' if end_time_hour >= 12 else 'AM'}"
        except Exception:
            return f"{int(start_time.split(':')[0]) + duration}:00 {start_time.split()[-1]}"

    def generate_neighbor(self, timetable: List[TimetableEntry]) -> List[TimetableEntry]:
        """Generate a neighboring solution with enforced splitting constraints"""
        neighbor = copy.deepcopy(timetable)
        modification_type = random.choice(['swap', 'reschedule', 'change_venue', 'split_venue'])
        
        # First enforce splitting constraints
        neighbor = self.enforce_splitting_constraints(neighbor)
        
        if modification_type == 'swap' and len(neighbor) >= 2:
            # Only swap non-split courses
            non_split_indices = [i for i, e in enumerate(neighbor) 
                               if e.course.course_id not in self.courses_requiring_splitting]
            if len(non_split_indices) >= 2:
                i, j = random.sample(non_split_indices, 2)
                neighbor[i], neighbor[j] = neighbor[j], neighbor[i]
                
        elif modification_type == 'reschedule':
            # Don't reschedule split courses' components independently
            eligible_indices = [i for i, e in enumerate(neighbor) 
                              if e.course.course_id not in self.courses_requiring_splitting]
            if eligible_indices:
                idx = random.choice(eligible_indices)
                entry = neighbor[idx]
                valid_times = []
                
                for time_slot in self.start_times:
                    temp_entry = copy.deepcopy(entry)
                    temp_entry.start_time = time_slot
                    temp_entry.end_time = self.calculate_end_time(time_slot, temp_entry.course.duration)
                    
                    conflict = False
                    for other_entry in neighbor:
                        if other_entry != entry and self.are_entries_conflicting(temp_entry, other_entry):
                            conflict = True
                            break
                    
                    if not conflict:
                        valid_times.append(time_slot)
                
                if valid_times:
                    new_time = random.choice(valid_times)
                    entry.start_time = new_time
                    entry.end_time = self.calculate_end_time(new_time, entry.course.duration)
        
        elif modification_type == 'change_venue':
            # Only change venues for non-split courses
            eligible_indices = [i for i, e in enumerate(neighbor) 
                              if e.course.course_id not in self.courses_requiring_splitting]
            if eligible_indices:
                idx = random.choice(eligible_indices)
                entry = neighbor[idx]
                
                suitable_venues = [v for v in self.venues 
                                 if v.room_type in entry.course.required_venue_types
                                 and v.capacity >= entry.course.student_count]
                
                if suitable_venues:
                    random.shuffle(suitable_venues)
                    for venue in suitable_venues:
                        temp_entry = copy.deepcopy(entry)
                        temp_entry.venue = venue
                        
                        conflict = False
                        for other_entry in neighbor:
                            if other_entry != entry and self.are_entries_conflicting(temp_entry, other_entry):
                                conflict = True
                                break
                        
                        if not conflict:
                            entry.venue = venue
                            break
        
        elif modification_type == 'split_venue':
            # Only split courses that aren't already marked for splitting
            eligible_courses = [e.course for e in neighbor 
                              if (e.course.student_count > max(v.capacity for v in self.venues 
                                                             if v.room_type in e.course.required_venue_types)
                                  and e.course.course_id not in self.courses_requiring_splitting)]
            
            if eligible_courses:
                course_to_split = random.choice(eligible_courses)
                entry_to_split = next(e for e in neighbor if e.course.course_id == course_to_split.course_id)
                
                required_types = course_to_split.required_venue_types
                suitable_venues = [v for v in self.venues 
                                 if v.room_type in required_types]
                
                if suitable_venues:
                    suitable_venues.sort(key=lambda x: -x.capacity)
                    remaining_students = course_to_split.student_count
                    new_entries = []
                    
                    # Remove original entry
                    neighbor = [e for e in neighbor if e.course.course_id != course_to_split.course_id]
                    
                    # Create new entries for each venue group
                    group_num = 1
                    while remaining_students > 0 and suitable_venues:
                        venue = suitable_venues.pop(0)
                        group_size = min(venue.capacity, remaining_students)
                        
                        new_course = copy.deepcopy(course_to_split)
                        new_course.student_count = group_size
                        
                        new_entry = TimetableEntry(
                            course=new_course,
                            venue=venue,
                            day=entry_to_split.day,
                            date=entry_to_split.date,
                            start_time=entry_to_split.start_time,
                            end_time=entry_to_split.end_time,
                            venue_group=group_num
                        )
                        new_entries.append(new_entry)
                        remaining_students -= group_size
                        group_num += 1
                    
                    if remaining_students == 0:
                        neighbor.extend(new_entries)
        
        return neighbor

    def optimize(self):
        """Run the hill climbing optimization with splitting enforcement"""
        start_time = time.time()
        for iteration in range(self.max_iterations):
            neighbor = self.generate_neighbor(self.current_timetable)
            neighbor = self.enforce_splitting_constraints(neighbor)  # Double-check constraints
            
            neighbor_score = self.evaluate_timetable(neighbor)
            
            if neighbor_score > self.best_score:
                self.current_timetable = neighbor
                self.best_score = neighbor_score
                self.best_timetable = copy.deepcopy(neighbor)
                
            self.history.append({
                'iteration': iteration,
                'current_score': self.evaluate_timetable(self.current_timetable),
                'best_score': self.best_score,
                'split_courses': len(self.courses_requiring_splitting)
            })
            
        # Final verification of split courses
        self.verify_split_courses()
                # ... existing optimization code ...
        self.complexity["actual_time"] = time.time() - start_time
        self.complexity["operations_per_second"] = (
            self.complexity["operations_estimate"] / self.complexity["actual_time"]
            if self.complexity["actual_time"] > 0 else "N/A"
        )

        return self.best_timetable

    def verify_split_courses(self):
        """Verify all courses requiring splitting were properly divided"""
        for course_id in self.courses_requiring_splitting:
            course_entries = [e for e in self.best_timetable if e.course.course_id == course_id]
            if len(course_entries) <= 1:
                print(f"Warning: Course {course_id} required splitting but wasn't properly divided")
                
                # Emergency splitting if not properly divided
                if course_entries:
                    single_entry = course_entries[0]
                    self.best_timetable = [e for e in self.best_timetable if e.course.course_id != course_id]
                    self.best_timetable.extend(self.split_course(single_entry))
    
    def split_course(self, entry: TimetableEntry) -> List[TimetableEntry]:
        """Force split a course across multiple venues"""
        course = entry.course
        required_types = course.required_venue_types
        suitable_venues = [v for v in self.venues 
                         if v.room_type in required_types]
        
        if not suitable_venues:
            return []
            
        suitable_venues.sort(key=lambda x: -x.capacity)
        remaining_students = course.student_count
        new_entries = []
        group_num = 1
        
        while remaining_students > 0 and suitable_venues:
            venue = suitable_venues.pop(0)
            group_size = min(venue.capacity, remaining_students)
            
            new_course = copy.deepcopy(course)
            new_course.student_count = group_size
            
            new_entry = TimetableEntry(
                course=new_course,
                venue=venue,
                day=entry.day,
                date=entry.date,
                start_time=entry.start_time,
                end_time=entry.end_time,
                venue_group=group_num
            )
            new_entries.append(new_entry)
            remaining_students -= group_size
            group_num += 1
        
        return new_entries if remaining_students == 0 else []

 
class GeneticAlgorithm:
    def __init__(self, initial_timetable, timetable_generator, start_date, end_date, population_size=5, mutation_rate=0.05):
        self.initial_timetable = copy.deepcopy(initial_timetable)
        self.timetable_generator = timetable_generator
        self.start_date = start_date
        self.end_date = end_date
        self.population_size = population_size
        self.mutation_rate = mutation_rate
        self.population = self.initialize_population()
        self.conflict_log = []
        self.fitness_cache = {}
        self.student_timetables = {}  # Added to store student schedules
        self.course_student_map = defaultdict(set)
        self.complexity = {
            "population_size": population_size,
            "courses": len(initial_timetable),
            "students": len(timetable_generator.student_course_map),
            "time_complexity": f"O(G*P*C²) where G=generations, P={population_size}, C={len(initial_timetable)}",
            "space_complexity": f"O(P*C) where P={population_size}, C={len(initial_timetable)}",
            "operations_estimate": 0  # Will be set in run()
        }
        
        # Identify combined courses to preserve them
        self.combined_courses = {}
        for entry in initial_timetable:
            if entry.is_combined and entry.is_primary:
                self.combined_courses[entry.course.course_id] = entry
                for c in entry.combined_courses:
                    self.combined_courses[c.course_id] = entry
        
        for student_id, courses in self.timetable_generator.student_course_map.items():
            for course_id in courses:
                self.course_student_map[course_id].add(student_id)
    
    def are_entries_conflicting(self, entry1, entry2):
        """Check if two timetable entries conflict with buffer time"""
        return TimetableGenerator.are_entries_conflicting(entry1, entry2, 
                                                        self.timetable_generator.student_course_map)
    
    def is_valid_timetable(self, timetable):
        """Check if timetable has no student conflicts"""
        student_schedule = defaultdict(list)
        
        for entry in timetable:
            students = set()
            if entry.is_combined:
                students.update(
                    sid for sid, courses in self.student_course_map.items()
                    if entry.course.course_id in courses or
                    any(c.course_id in courses for c in entry.combined_courses)
                )
            else:
                students.update(
                    sid for sid, courses in self.student_course_map.items()
                    if entry.course.course_id in courses
                )
            
            for student in students:
                student_schedule[student].append(entry)
        
        # Check each student's schedule for conflicts
        for student, entries in student_schedule.items():
            for i in range(len(entries)):
                for j in range(i+1, len(entries)):
                    if self.are_entries_conflicting(entries[i], entries[j]):
                        return False
        return True
    
    def evaluate_timetable(self, best_timetable: List[TimetableEntry]) -> Dict[str, Any]:
        total_conflicts = 0
        venue_utilization = []
        daily_load = defaultdict(int)
        venues_used = set()
        scheduled_courses = set()

        for i in range(len(best_timetable)):
            entry1 = best_timetable[i]
            scheduled_courses.add(entry1.course.course_id)
            daily_load[entry1.date] += 1
            venue_utilization.append(entry1.course.student_count / entry1.venue.capacity)
            venues_used.add(entry1.venue.venue_id)

            for j in range(i + 1, len(best_timetable)):
                entry2 = best_timetable[j]
                if self.are_entries_conflicting(entry1, entry2):
                    total_conflicts += 1

        avg_utilization = np.mean(venue_utilization) if venue_utilization else 0
        max_daily = max(daily_load.values(), default=0)
        num_venues = len(venues_used)
        
        # Count unscheduled courses
        all_courses = {c.course_id for c in self.timetable_generator.courses if c.student_count > 0}
        unscheduled = len(all_courses - scheduled_courses)

        return {
            'total_conflicts': total_conflicts,
            'avg_utilization': avg_utilization,
            'max_daily': max_daily,
            'num_venues': num_venues,
            'unscheduled_courses': unscheduled
        }

    def fitness(self, individual):
        # Use cached fitness if available
        individual_hash = hash(tuple((e.course.course_id, e.date, e.start_time, e.venue.venue_id) for e in individual))
        if individual_hash in self.fitness_cache:
            return self.fitness_cache[individual_hash]
            
        metrics = self.evaluate_timetable(individual)
        
        # Penalize heavily for unscheduled courses
        unscheduled_penalty = metrics['unscheduled_courses'] * 1000
        
        # Calculate fitness score
        score = (
            -metrics['total_conflicts'] * 100 
            + metrics['avg_utilization'] * 200 
            - metrics['max_daily'] * 50 
            + metrics['num_venues'] * 30
            - unscheduled_penalty
        )
        
        self.fitness_cache[individual_hash] = score
        return score

    def initialize_population(self):
        population = []
        
        # First individual is the original timetable
        population.append(copy.deepcopy(self.initial_timetable))
        
        # Create remaining individuals with variations
        for _ in range(self.population_size - 1):
            individual = self.create_random_timetable()
            population.append(individual)
            
        return population

    def create_random_timetable(self):
        # Start with combined courses from original timetable
        random_timetable = []
        combined_courses_added = set()
        
        # First add all combined courses
        for entry in self.initial_timetable:
            if entry.is_combined and entry.is_primary:
                random_timetable.append(copy.deepcopy(entry))
                combined_courses_added.add(entry.course.course_id)
                for c in entry.combined_courses:
                    combined_courses_added.add(c.course_id)
        
        # Then add non-combined courses with random scheduling
        days = self.timetable_generator.days
        start_times = self.timetable_generator.start_times
        
        existing_courses = {entry.course.course_id for entry in self.initial_timetable}
        unscheduled_courses = [
            c for c in self.timetable_generator.courses 
            if c.course_id not in existing_courses and c.student_count > 0 and c.course_id not in combined_courses_added
        ]

        current_date = self.start_date
        valid_dates = []
        while current_date <= self.end_date:
            if not self.timetable_generator.is_holiday(current_date) and \
               current_date.strftime("%A") in self.timetable_generator.days:
                valid_dates.append(current_date.strftime("%Y-%m-%d"))
            current_date += timedelta(days=1)

        for course in unscheduled_courses:
            if course.course_id in combined_courses_added:
                continue
                
            required_venue_types = course.required_venue_types
            available_venues = [
                v for v in self.timetable_generator.venues 
                if v.room_type in required_venue_types
            ]
            
            if not available_venues or not valid_dates:
                continue
                
            available_venues.sort(key=lambda x: -x.capacity)
            remaining_students = course.student_count
            venue_groups = []
            
            while remaining_students > 0 and available_venues:
                venue = available_venues[0]
                group_size = min(venue.capacity, remaining_students)
                venue_groups.append((venue, group_size))
                remaining_students -= group_size
                available_venues.remove(venue)
            
            if remaining_students > 0:
                continue
            
            # Find suitable date and time that doesn't cause conflicts
            suitable_slot_found = False
            for date in valid_dates:
                for time_slot in start_times:
                    # Check if this slot would cause conflicts
                    temp_entry = TimetableEntry(
                        course=course,
                        venue=venue_groups[0][0],  # Just check with first venue
                        day=datetime.strptime(date, "%Y-%m-%d").strftime("%A"),
                        date=date,
                        start_time=time_slot,
                        end_time=self.timetable_generator.calculate_end_time(time_slot, course.duration),
                        venue_group=1
                    )
                    
                    conflict = False
                    for existing_entry in random_timetable:
                        if self.are_entries_conflicting(temp_entry, existing_entry):
                            conflict = True
                            break
                    
                    if not conflict:
                        exam_date = date
                        exam_day = datetime.strptime(date, "%Y-%m-%d").strftime("%A")
                        start_time = time_slot
                        end_time = self.timetable_generator.calculate_end_time(start_time, course.duration)
                        suitable_slot_found = True
                        break
                
                if suitable_slot_found:
                    break
            
            if not suitable_slot_found:
                continue

            for group_num, (venue, group_size) in enumerate(venue_groups, 1):
                random_timetable.append(TimetableEntry(
                    course=course,
                    venue=venue,
                    day=exam_day,
                    date=exam_date,
                    start_time=start_time,
                    end_time=end_time,
                    venue_group=group_num
                ))

        return random_timetable

    def mutate(self, timetable):
        start_times = self.timetable_generator.start_times
        current_date = self.start_date
        valid_dates = []
        while current_date <= self.end_date:
            if not self.timetable_generator.is_holiday(current_date) and \
            current_date.strftime("%A") in self.timetable_generator.days:
                valid_dates.append(current_date.strftime("%Y-%m-%d"))
            current_date += timedelta(days=1)

        for i in range(len(timetable)):
            if random.random() < self.mutation_rate:
                entry = timetable[i]
                
                # Skip mutation for combined courses
                if entry.is_combined:
                    continue
                
                # Mutate date (30% chance)
                if random.random() < 0.3 and valid_dates:
                    new_date = random.choice(valid_dates)
                    entry.date = new_date
                    entry.day = datetime.strptime(new_date, "%Y-%m-%d").strftime("%A")
                
                # Mutate time slot (40% chance) - only to non-conflicting slots
                if random.random() < 0.4:
                    valid_times = []
                    for time_slot in start_times:
                        temp_entry = copy.deepcopy(entry)
                        temp_entry.start_time = time_slot
                        temp_entry.end_time = self.timetable_generator.calculate_end_time(
                            time_slot, temp_entry.course.duration
                        )
                        
                        conflict = False
                        for other_entry in timetable:
                            if other_entry != entry and self.are_entries_conflicting(temp_entry, other_entry):
                                conflict = True
                                break
                        
                        if not conflict:
                            valid_times.append(time_slot)
                    
                    if valid_times:
                        entry.start_time = random.choice(valid_times)
                        entry.end_time = self.timetable_generator.calculate_end_time(
                            entry.start_time, entry.course.duration
                        )
                
                # Mutate venue (30% chance) - only to compatible venues
                if random.random() < 0.3:
                    suitable_venues = [
                        v for v in self.timetable_generator.venues 
                        if v.room_type in entry.course.required_venue_types
                        and v.capacity >= entry.course.student_count
                    ]
                    if suitable_venues:
                        entry.venue = min(
                            suitable_venues,
                            key=lambda v: abs(v.capacity - entry.course.student_count))
        return timetable

    def select_parents(self):
        # Tournament selection with size 3
        tournament_size = 2
        parents = []
        
        for _ in range(2):
            participants = random.sample(self.population, tournament_size)
            winner = max(participants, key=lambda ind: self.fitness(ind))
            parents.append(winner)
            
        return parents[0], parents[1]

    def crossover(self, parent1, parent2):
        # Preserve combined courses from parent1
        child = []
        combined_courses_added = set()
        
        # First add all combined courses from parent1
        for entry in parent1:
            if entry.is_combined and entry.is_primary:
                child.append(copy.deepcopy(entry))
                combined_courses_added.add(entry.course.course_id)
                for c in entry.combined_courses:
                    combined_courses_added.add(c.course_id)
        
        # Then add non-combined courses from either parent
        parent1_courses = {entry.course.course_id for entry in parent1 if not entry.is_combined}
        parent2_courses = {entry.course.course_id for entry in parent2 if not entry.is_combined}
        
        combined_courses = parent1_courses.union(parent2_courses)
        
        for course_id in combined_courses:
            if course_id in combined_courses_added:
                continue
                
            source_parent = random.choice([parent1, parent2])
            entry = next((e for e in source_parent if e.course.course_id == course_id and not e.is_combined), None)
            if entry:
                child.append(copy.deepcopy(entry))
                
        return child

    
    def run(self, generations=2, episodes_per_generation=2):
        best_fitness = float('-inf')
        best_timetable = []
        no_improvement = 0
        max_no_improvement = 2
        start_time = time.time()
        self.complexity["generations"] = generations
        self.complexity["episodes_per_generation"] = episodes_per_generation
        self.complexity["operations_estimate"] = (
            generations * episodes_per_generation *
            self.complexity["population_size"] *
            len(self.population[0]) * len(self.population[0])
        )

        for generation in range(generations):
            print(f"Starting generation {generation + 1}/{generations}")
             
            for episode in range(episodes_per_generation):
                new_population = []
                
                self.population.sort(key=lambda x: self.fitness(x), reverse=True)
                elite_size = max(1, int(self.population_size * 0.1))
                new_population.extend(self.population[:elite_size])
                
                while len(new_population) < self.population_size:
                    parent1, parent2 = self.select_parents()
                    child = self.crossover(parent1, parent2)
                    child = self.mutate(child)
                    new_population.append(child)
                
                self.population = new_population
                
                self.population.sort(key=lambda x: self.fitness(x), reverse=True)
                current_best_fitness = self.fitness(self.population[0])
                
                if current_best_fitness > best_fitness:
                    best_fitness = current_best_fitness
                    best_timetable = copy.deepcopy(self.population[0])
                    no_improvement = 0
                    print(f"New best fitness: {best_fitness}")
                else:
                    no_improvement += 1
                    if no_improvement >= max_no_improvement:
                        print(f"Early stopping at generation {generation + 1}")
                        break
            
            if no_improvement >= max_no_improvement:
                break
        
        # Apply hill climbing to the best timetable for local optimization
        print("Applying hill climbing optimization to best timetable...")
        hc_optimizer = HillClimbingOptimizer(
            best_timetable,
            self.timetable_generator.student_course_map,
            self.timetable_generator.venues,  # Pass the venues here
            self.timetable_generator.courses,  # Add courses parameter
            max_iterations=10
        )
        best_timetable = hc_optimizer.optimize()
         
        self.ensure_all_courses_scheduled(best_timetable)
        self.allocate_chairs_for_best(best_timetable)
        self.complexity["actual_time"] = time.time() - start_time
        self.complexity["operations_per_second"] = (
            self.complexity["operations_estimate"] / self.complexity["actual_time"]
            if self.complexity["actual_time"] > 0 else "N/A"
        )
        
        return best_timetable
    
 
    def ensure_all_courses_scheduled(self, timetable):
        scheduled_courses = {entry.course.course_id for entry in timetable}
        all_courses = {c.course_id for c in self.timetable_generator.courses if c.student_count > 0}
        unscheduled_courses = all_courses - scheduled_courses
        
        if not unscheduled_courses:
            return
            
        print(f"Found {len(unscheduled_courses)} unscheduled courses, attempting to schedule them...")
        
        current_date = self.start_date
        valid_dates = []
        while current_date <= self.end_date:
            if not self.timetable_generator.is_holiday(current_date) and \
            current_date.strftime("%A") in self.timetable_generator.days:
                valid_dates.append(current_date.strftime("%Y-%m-%d"))
            current_date += timedelta(days=1)
        
        # Get all venues that haven't been used yet
        used_venues = {entry.venue.venue_id for entry in timetable}
        available_venues = [v for v in self.timetable_generator.venues 
                        if v.venue_id not in used_venues]
        
        for course_id in unscheduled_courses:
            course = next((c for c in self.timetable_generator.courses if c.course_id == course_id), None)
            if not course or course.student_count == 0:
                continue
                
            required_venue_types = course.required_venue_types
            suitable_venues = sorted(
                [v for v in available_venues 
                if v.room_type in required_venue_types],
                key=lambda x: -x.capacity  # Sort by capacity descending
            )
            
            if not suitable_venues:
                print(f"No suitable venues available for course {course.course_id}")
                continue
                
            # Split students across multiple venues if needed
            remaining_students = course.student_count
            venue_groups = []
            
            while remaining_students > 0 and suitable_venues:
                venue = suitable_venues[0]
                group_size = min(venue.capacity, remaining_students)
                venue_groups.append((venue, group_size))
                remaining_students -= group_size
                suitable_venues.remove(venue)
            
            if remaining_students > 0:
                print(f"Couldn't find enough capacity for course {course.course_id}")
                continue
            
            # Find the best time slot that works for all venue groups
            best_date = None
            best_time = None
            min_conflicts = float('inf')
            
            for date in valid_dates:
                for time_slot in self.timetable_generator.start_times:
                    # Check if this time would cause conflicts
                    temp_entries = []
                    for venue, group_size in venue_groups:
                        temp_entry = TimetableEntry(
                            course=course,
                            venue=venue,
                            day=datetime.strptime(date, "%Y-%m-%d").strftime("%A"),
                            date=date,
                            start_time=time_slot,
                            end_time=self.timetable_generator.calculate_end_time(time_slot, course.duration),
                            venue_group=1
                        )
                        temp_entries.append(temp_entry)
                    
                    # Check conflicts with existing timetable
                    conflicts = 0
                    for temp_entry in temp_entries:
                        for existing_entry in timetable:
                            if self.are_entries_conflicting(temp_entry, existing_entry):
                                conflicts += 1
                                break
                    
                    if conflicts < min_conflicts:
                        min_conflicts = conflicts
                        best_date = date
                        best_time = time_slot
            
            if best_date and best_time:
                # Add all venue groups to timetable
                for group_num, (venue, group_size) in enumerate(venue_groups, 1):
                    timetable.append(TimetableEntry(
                        course=course,
                        venue=venue,
                        day=datetime.strptime(best_date, "%Y-%m-%d").strftime("%A"),
                        date=best_date,
                        start_time=best_time,
                        end_time=self.timetable_generator.calculate_end_time(best_time, course.duration),
                        venue_group=group_num
                    ))
                print(f"Scheduled course {course.course_id} across {len(venue_groups)} venues on {best_date} at {best_time}")
    
    
    def allocate_chairs_for_best(self, best_timetable):
        db = Database()
        processed_groups = set()
        
        # First pass: Handle combined courses
        for entry in best_timetable:
            if entry.is_combined and entry.is_primary:
                group_key = (entry.date, entry.start_time, entry.venue.venue_id)
                if group_key in processed_groups:
                    continue
                processed_groups.add(group_key)
                
                # Get all courses in this combined group sorted alphabetically
                group_courses = sorted([entry.course] + entry.combined_courses, 
                                    key=lambda c: c.course_id)
                
                current_chair = 1  # Start at chair 1 for first course
                course_gap = 2     # 2-chair gap between courses

                for course_index, course in enumerate(group_courses):
                    # Get students for this course sorted alphabetically
                    students = db.fetch_students_by_course(course.course_id)
                    students.sort(key=lambda s: (s['last_name'], s['first_name']))
                    
                    # Assign chairs to students
                    for student in students:
                        student_id = student['student_id']
                        if student_id not in self.student_timetables:
                            self.student_timetables[student_id] = StudentTimetable(
                                student_id=student['student_id'],
                                first_name=student['first_name'],
                                last_name=student['last_name'],
                                email=student['email'],
                                phone_number=student['phone_number'],
                                address=student['address'],
                                program_name=student['program_name'],
                                year=student['year'],
                                courses=self.timetable_generator.get_student_courses(student['student_id'])
                            )
                        
                        # Create exam entry with combined course info
                        exam_entry = TimetableEntry(
                            course=course,
                            venue=entry.venue,
                            day=entry.day,
                            date=entry.date,
                            start_time=entry.start_time,
                            end_time=entry.end_time,
                            venue_group=entry.venue_group,
                            combined_courses=[c for c in group_courses if c != course],
                            is_combined=True,
                            is_primary=(course == group_courses[0]))
                        
                        self.student_timetables[student_id].add_exam(exam_entry, current_chair)
                        current_chair += 1  # Move to next chair

                    # Add gap after course if not last in group
                    if course_index < len(group_courses) - 1:
                        current_chair += course_gap

        # Second pass: Handle split courses (non-combined courses that use multiple venues)
        split_courses_processed = set()
        for entry in best_timetable:
            if entry.is_combined or entry.course.course_id in split_courses_processed:
                continue
                
            # Find all venue groups for this course
            venue_entries = [e for e in best_timetable 
                        if e.course.course_id == entry.course.course_id]
            
            if len(venue_entries) > 1:  # This is a split course
                split_courses_processed.add(entry.course.course_id)
                
                # Get all students sorted alphabetically
                students = db.fetch_students_by_course(entry.course.course_id)
                students.sort(key=lambda s: (s['last_name'], s['first_name']))
                
                # Calculate how many students go to each venue
                total_students = len(students)
                venue_capacities = [e.venue.capacity for e in venue_entries]
                total_capacity = sum(venue_capacities)
                
                # Distribute students proportionally
                students_per_venue = [
                    min(cap, (total_students * cap) // total_capacity) 
                    for cap in venue_capacities
                ]
                remainder = total_students - sum(students_per_venue)
                
                # Distribute remaining students
                for i in range(remainder):
                    students_per_venue[i % len(venue_entries)] += 1
                
                # Assign students to venues
                student_index = 0
                for venue_entry, group_size in zip(venue_entries, students_per_venue):
                    group_students = students[student_index:student_index + group_size]
                    
                    # Assign chairs starting from 1 in each venue
                    for chair_num, student in enumerate(group_students, 1):
                        student_id = student['student_id']
                        if student_id not in self.student_timetables:
                            self.student_timetables[student_id] = StudentTimetable(
                                student_id=student['student_id'],
                                first_name=student['first_name'],
                                last_name=student['last_name'],
                                email=student['email'],
                                phone_number=student['phone_number'],
                                address=student['address'],
                                program_name=student['program_name'],
                                year=student['year'],
                                courses=self.timetable_generator.get_student_courses(student['student_id'])
                            )
                        
                        self.student_timetables[student_id].add_exam(venue_entry, chair_num)
                    
                    student_index += group_size

        # Third pass: Handle regular non-split, non-combined courses
        regular_courses_processed = set()
        for entry in best_timetable:
            if (entry.is_combined or 
                entry.course.course_id in split_courses_processed or
                entry.course.course_id in regular_courses_processed):
                continue
            
            regular_courses_processed.add(entry.course.course_id)
            
            # Get students sorted alphabetically
            students = db.fetch_students_by_course(entry.course.course_id)
            students.sort(key=lambda s: (s['last_name'], s['first_name']))
            
            # Assign chairs starting from 1
            for chair_num, student in enumerate(students, 1):
                student_id = student['student_id']
                if student_id not in self.student_timetables:
                    self.student_timetables[student_id] = StudentTimetable(
                        student_id=student['student_id'],
                        first_name=student['first_name'],
                        last_name=student['last_name'],
                        email=student['email'],
                        phone_number=student['phone_number'],
                        address=student['address'],
                        program_name=student['program_name'],
                        year=student['year'],
                        courses=self.timetable_generator.get_student_courses(student['student_id'])
                    )
                
                self.student_timetables[student_id].add_exam(entry, chair_num)

        db.close()
    

    def format_student_timetables(self):
        """Format the student timetables for API response, ensuring no duplicate courses"""
        formatted = {}
        
        for student_id, student in self.student_timetables.items():
            # Create a dictionary to ensure we only keep one entry per course
            unique_exams = {}
            
            for exam in student.exam_schedule:
                course_id = exam['course_id']
                if course_id not in unique_exams:
                    unique_exams[course_id] = exam
                else:
                    # If we find a duplicate, keep the one with the earliest date/time
                    existing = unique_exams[course_id]
                    existing_datetime = datetime.strptime(f"{existing['date']} {existing['start_time']}", "%Y-%m-%d %I:%M %p")
                    new_datetime = datetime.strptime(f"{exam['date']} {exam['start_time']}", "%Y-%m-%d %I:%M %p")
                    
                    if new_datetime < existing_datetime:
                        unique_exams[course_id] = exam
            
            formatted[student_id] = {
                "student_id": student.student_id,
                "name": f"{student.first_name} {student.last_name}",
                "program": student.program_name,
                "year": student.year,
                "exams": sorted(unique_exams.values(), key=lambda x: (x['date'], x['start_time']))
            }
        
        return formatted

def calculate_easter(year):
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 16
    h = (19 * a + b - d - g + 15) % 30
    l = (32 + 2 * e + 2 * g - h - 90) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return datetime(year, month, day)

def get_zimbabwe_holidays(year):
    """Calculate Zimbabwe holidays for a given year with proper month handling"""
    holidays = []
    
    # Fixed date holidays (month, day)
    fixed_holidays = [
        (1, 1),   # New Year's Day
        (3, 8),   # International Women's Day (fixed month to 3 for March)
        (5, 1),   # Workers' Day
        (4, 18),  # Independence Day
        (5, 25),  # Africa Day
        (12, 25), # Christmas Day
        (12, 26)  # Boxing Day
    ]
    
    try:
        # Calculate Easter
        easter_date = calculate_easter(year)
        good_friday = easter_date - timedelta(days=2)
        holy_saturday = easter_date - timedelta(days=1)
        
        # Add Easter-related holidays (don't adjust these)
        holidays.append(good_friday.strftime('%d/%m/%Y'))
        holidays.append(holy_saturday.strftime('%d/%m/%Y'))
        
        # Add Heroes' Day (first Monday of July) and day after
        july_calendar = calendar.monthcalendar(year, 7)
        first_monday_july = july_calendar[0][calendar.MONDAY] if july_calendar[0][calendar.MONDAY] != 0 else july_calendar[1][calendar.MONDAY]
        holidays.append(f"{first_monday_july:02d}/07/{year}")  # Heroes' Day
        holidays.append(f"{(first_monday_july + 1):02d}/07/{year}")  # Day after Heroes' Day
        
        # Add fixed date holidays with Sunday adjustment
        for month, day in fixed_holidays:
            try:
                date = datetime(year, month, day)
                weekday = date.weekday()
                
                # If Sunday and not Easter-related, move to Monday
                if weekday == 6 and (month, day) not in [
                    (good_friday.month, good_friday.day),
                    (holy_saturday.month, holy_saturday.day)
                ]:
                    date += timedelta(days=1)
                
                holidays.append(date.strftime('%d/%m/%Y'))
            except ValueError as e:
                print(f"Error processing holiday {month}/{day}/{year}: {str(e)}")
                continue
        
        return holidays
    
    except Exception as e:
        print(f"Error calculating holidays for year {year}: {str(e)}")
        # Fallback to basic holidays if calculation fails
        return [
            f"01/01/{year}",  # New Year's Day
            f"08/03/{year}",  # International Women's Day
            f"01/05/{year}",  # Workers' Day
            f"18/04/{year}",  # Independence Day
            f"25/05/{year}",  # Africa Day
            f"25/12/{year}",  # Christmas Day
            f"26/12/{year}"   # Boxing Day
        ]

@app.route('/api/notifications', methods=['POST'])
def add_notification():
    data = request.json
    notification = {
        "id": len(notifications) + 1,
        "message": data.get("message"),
        "type": data.get("type", "info"),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }
    notifications.append(notification)
    return jsonify(notification), 201

@app.route('/api/notifications', methods=['GET'])
def get_notifications():
    return jsonify(notifications)

@app.route('/api/notifications/clear', methods=['DELETE'])
def clear_notifications():
    notifications.clear()
    return jsonify({"message": "All notifications cleared"}), 200

@app.route('/api/set-exam-dates', methods=['POST'])
def set_exam_dates():
    global custom_start_date, custom_end_date
    data = request.json
    start_date_str = data.get('start_date')
    end_date_str = data.get('end_date')
    
    if not start_date_str or not end_date_str:
        return jsonify({"error": "Both start and end dates are required."}), 400

    try:
        custom_start_date = datetime.strptime(start_date_str, "%Y-%m-%d")
        custom_end_date = datetime.strptime(end_date_str, "%Y-%m-%d")
        
        if custom_end_date <= custom_start_date:
            return jsonify({"error": "End date must be after start date."}), 400
            
        return jsonify({
            "message": f"Exam period set from {custom_start_date.strftime('%Y-%m-%d')} to {custom_end_date.strftime('%Y-%m-%d')}",
            "start_date": custom_start_date.strftime("%Y-%m-%d"),
            "end_date": custom_end_date.strftime("%Y-%m-%d")
        }), 200
    except ValueError as e:
        return jsonify({"error": "Invalid date format. Please use 'yyyy-mm-dd'."}), 400

@app.route('/api/set-start-date', methods=['POST'])
def set_start_date():
    global custom_start_date
    data = request.json
    date_str = data.get('date')
    
    if not date_str:
        return jsonify({"error": "Date is required."}), 400

    try:
        custom_start_date = datetime.strptime(date_str, "%Y-%m-%d")
        return jsonify({
            "message": f"Start date set to {custom_start_date.strftime('%Y-%m-%d')}",
            "date": custom_start_date.strftime("%Y-%m-%d")
        }), 200
    except ValueError as e:
        return jsonify({"error": "Invalid date format. Please use 'yyyy-mm-dd'."}), 400

@app.route('/api/generate-timetable', methods=['GET'])
def api_generate_timetable():
    global custom_start_date, custom_end_date, custom_holidays
    db = None
    try:
        if custom_start_date is None or custom_end_date is None:
            return jsonify({"error": "Exam dates not set. Please call /api/set-exam-dates first."}), 400

        current_year = custom_start_date.year
        holidays = get_zimbabwe_holidays(current_year)
        holidays.extend(custom_holidays)  # Combine national and custom holidays

        db = Database()
        courses_data = db.fetch_courses()
        student_counts = db.count_students_per_course()
        courses_without_students = list(set(course['course_id'] for course in courses_data) - set(student_counts.keys()))

        venues_data = db.fetch_venues()
        instructors = {instructor['instructor_id']: f"{instructor['first_name']} {instructor['last_name']}" 
                      for instructor in db.fetch_instructors()}
        
        courses = []
        for course in courses_data:
            count_info = student_counts.get(course['course_id'], {'student_count': 0})
            if count_info['student_count'] > 0:
                courses.append(Course(
                    course_id=course['course_id'],
                    course_name=course['course_name'],
                    department=course['department'],
                    exam_type=course['exam_type'],
                    instructor_id=course['instructor_id'],
                    duration=course['duration'],
                    description=course['description'],
                    student_count=count_info['student_count']
                ))

        venues = [Venue(venue['venue_id'], venue['name'], venue['room_number'], 
                       venue['capacity'], venue['room_type']) for venue in venues_data]

        timetable_generator = TimetableGenerator(courses, venues, holidays)
        start_date = custom_start_date
        end_date = custom_end_date
        result = timetable_generator.generate_timetable(custom_start_date, custom_end_date)

        if not result.get("success"):
            db.close()
            return jsonify(result), 400

        # Prepare the timetable response with all venue groups
        formatted_timetable = []
        
        # First handle combined courses
        combined_courses_added = set()
        for entry in timetable_generator.timetable:
            if entry.is_combined and entry.is_primary:
                # Add primary course entry
                formatted_timetable.append({
                    "course_id": entry.course.course_id,
                    "course_name": entry.course.course_name,
                    "department": entry.course.department,
                    "exam_type": entry.course.exam_type,
                    "instructor_id": entry.course.instructor_id,
                    "instructor_name": instructors.get(entry.course.instructor_id, "Unknown Instructor"),
                    "duration": entry.course.duration,
                    "student_count": entry.course.student_count,
                    "venue_id": entry.venue.venue_id,
                    "venue_name": entry.venue.combined_name,
                    "venue_capacity": entry.venue.capacity,
                    "room_number": entry.venue.room_number,
                    "day": entry.day,
                    "date": entry.date,
                    "start_time": entry.start_time,
                    "end_time": entry.end_time,
                    "venue_group": entry.venue_group,
                    "scheduled": entry.course.scheduled,
                    "student_group_size": entry.course.student_count,
                    "combined_courses": [c.course_id for c in entry.combined_courses],
                    "is_combined": True,
                    "is_primary": True
                })
                combined_courses_added.add(entry.course.course_id)
                
                # Add entries for each combined course
                for combined_course in entry.combined_courses:
                    formatted_timetable.append({
                        "course_id": combined_course.course_id,
                        "course_name": combined_course.course_name,
                        "department": combined_course.department,
                        "exam_type": combined_course.exam_type,
                        "instructor_id": combined_course.instructor_id,
                        "instructor_name": instructors.get(combined_course.instructor_id, "Unknown Instructor"),
                        "duration": combined_course.duration,
                        "student_count": combined_course.student_count,
                        "venue_id": entry.venue.venue_id,
                        "venue_name": entry.venue.combined_name,
                        "venue_capacity": entry.venue.capacity,
                        "room_number": entry.venue.room_number,
                        "day": entry.day,
                        "date": entry.date,
                        "start_time": entry.start_time,
                        "end_time": entry.end_time,
                        "venue_group": entry.venue_group,
                        "scheduled": combined_course.scheduled,
                        "student_group_size": combined_course.student_count,
                        "combined_courses": [entry.course.course_id] + [c.course_id for c in entry.combined_courses if c != combined_course],
                        "is_combined": True,
                        "is_primary": False
                    })
                    combined_courses_added.add(combined_course.course_id)
        
        # Then handle non-combined courses with venue groups
        for entry in timetable_generator.timetable:
            if entry.course.course_id in combined_courses_added:
                continue
                
            # Find the group size for this venue from the course's venue_groups
            group_size = next((size for v, size in entry.course.venue_groups 
                             if v.venue_id == entry.venue.venue_id), entry.course.student_count)
            
            formatted_timetable.append({
                "course_id": entry.course.course_id,
                "course_name": entry.course.course_name,
                "department": entry.course.department,
                "exam_type": entry.course.exam_type,
                "instructor_id": entry.course.instructor_id,
                "instructor_name": instructors.get(entry.course.instructor_id, "Unknown Instructor"),
                "duration": entry.course.duration,
                "student_count": entry.course.student_count,
                "venue_id": entry.venue.venue_id,
                "venue_name": entry.venue.combined_name,
                "venue_capacity": entry.venue.capacity,
                "room_number": entry.venue.room_number,
                "day": entry.day,
                "date": entry.date,
                "start_time": entry.start_time,
                "end_time": entry.end_time,
                "venue_group": entry.venue_group,
                "scheduled": entry.course.scheduled,
                "student_group_size": group_size,
                "combined_courses": [],
                "is_combined": False,
                "is_primary": False
            })

        unscheduled_courses = []
        for course in courses:
            if not course.scheduled and course.student_count > 0:
                unscheduled_courses.append({
                    "course_id": course.course_id,
                    "course_name": course.course_name,
                    "student_count": course.student_count,
                    "issues": course.scheduling_issues if course.scheduling_issues else ["No suitable time slot found within the given constraints"]
                })
                

        db.close()
        return jsonify({
            "timetable": formatted_timetable,
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": end_date.strftime("%Y-%m-%d"),
            "unscheduled_courses": unscheduled_courses,
            "courses_without_students": courses_without_students,
            "message": "Timetable generated successfully with all venue groups",
            "diagnostics": result.get("diagnostics", {})
        })

    except Exception as e:
        if db:
            db.close()
        notification = {
            "message": f"Error generating timetable: {str(e)}",
            "type": "error"
        }
        requests.post('http://localhost:5000/api/notifications', json=notification)
        return jsonify(error=str(e)), 500

@app.route('/api/analysis', methods=['GET'])
def analysis():
    global custom_start_date
    db = None
    try:
        if custom_start_date is None:
            return jsonify({"error": "No start date set. Call /api/set-start-date first."}), 400

        db = Database()
        
        courses = db.fetch_courses()
        venues = db.fetch_venues()
        students = db.fetch_students()
        instructors = db.fetch_instructors()
        student_counts = db.count_students_per_course()
        
        total_courses = len(courses)
        total_venues = len(venues)
        total_students = len(students)
        total_instructors = len(instructors)
        
        avg_courses_per_student = 0
        if students:
            total_enrollments = sum(1 for s in students for c in [s['course_id1'], s['course_id2'], 
                                  s['course_id3'], s['course_id4'], s['course_id5']] if c is not None)
            avg_courses_per_student = total_enrollments / total_students
        
        venue_util = min(100, int((total_courses / total_venues) * 100)) if total_venues > 0 else 0
        instructor_util = min(100, int((total_courses / total_instructors) * 100)) if total_instructors > 0 else 0
        
        courses_with_counts = []
        for course in courses:
            count_info = student_counts.get(course['course_id'], {'student_count': 0})
            courses_with_counts.append({
                'course_id': course['course_id'],
                'course_name': course['course_name'],
                'department': course['department'],
                'exam_type': course['exam_type'],
                'student_count': count_info['student_count']
            })
        
        courses_with_counts.sort(key=lambda x: -x['student_count'])
        
        department_stats = defaultdict(lambda: {'courses': 0, 'students': 0})
        for course in courses_with_counts:
            department_stats[course['department']]['courses'] += 1
            department_stats[course['department']]['students'] += course['student_count']
        
        exam_type_stats = defaultdict(int)
        for course in courses:
            exam_type_stats[course['exam_type']] += 1
        
        venue_capacity_stats = {
            'under_50': sum(1 for v in venues if v['capacity'] < 50),
            '50_100': sum(1 for v in venues if 50 <= v['capacity'] < 100),
            '100_200': sum(1 for v in venues if 100 <= v['capacity'] < 200),
            'over_200': sum(1 for v in venues if v['capacity'] >= 200)
        }
        
        year_distribution = defaultdict(int)
        for student in students:
            year_distribution[student['year']] += 1
        
        program_distribution = defaultdict(int)
        for student in students:
            program_distribution[student['program_name']] += 1
        
        bar_graph_data = {
            'labels': [f"{c['course_id']}: {c['course_name']}" for c in courses_with_counts],
            'datasets': [{
                'label': 'Number of Students',
                'data': [c['student_count'] for c in courses_with_counts],
                'backgroundColor': [
                    f'rgba({random.randint(50, 200)}, {random.randint(50, 200)}, {random.randint(50, 200)}, 0.7)'
                    for _ in courses_with_counts
                ],
                'borderWidth': 1
            }]
        }
        
        department_pie_data = {
            'labels': list(department_stats.keys()),
            'datasets': [{
                'data': [dept['students'] for dept in department_stats.values()],
                'backgroundColor': [
                    f'rgba({random.randint(50, 200)}, {random.randint(50, 200)}, {random.randint(50, 200)}, 0.7)'
                    for _ in department_stats
                ]
            }]
        }
        
        exam_type_pie_data = {
            'labels': list(exam_type_stats.keys()),
            'datasets': [{
                'data': list(exam_type_stats.values()),
                'backgroundColor': [
                    'rgba(255, 99, 132, 0.7)',
                    'rgba(54, 162, 235, 0.7)',
                    'rgba(255, 206, 86, 0.7)'
                ]
            }]
        }
        
        venue_capacity_data = {
            'labels': ['Under 50', '50-100', '100-200', 'Over 200'],
            'datasets': [{
                'data': list(venue_capacity_stats.values()),
                'backgroundColor': [
                    'rgba(75, 192, 192, 0.7)',
                    'rgba(153, 102, 255, 0.7)',
                    'rgba(255, 159, 64, 0.7)',
                    'rgba(199, 199, 199, 0.7)'
                ]
            }]
        }
        
        db.close()
        
        return jsonify({
            "basicStats": {
                "totalCourses": total_courses,
                "totalVenues": total_venues,
                "totalStudents": total_students,
                "totalInstructors": total_instructors,
                "avgCoursesPerStudent": round(avg_courses_per_student, 2),
                "venueUtilization": venue_util,
                "instructorUtilization": instructor_util,
                "startDate": custom_start_date.strftime("%Y-%m-%d")
            },
            "studentDistribution": {
                "byCourse": {
                    "barGraph": bar_graph_data,
                    "topCourses": courses_with_counts[:5],
                    "leastCourses": courses_with_counts[-5:] if len(courses_with_counts) > 5 else courses_with_counts
                },
                "byDepartment": {
                    "pieChart": department_pie_data,
                    "stats": [{"department": k, **v} for k, v in department_stats.items()]
                },
                "byYear": {
                    "data": [{"year": k, "count": v} for k, v in year_distribution.items()]
                },
                "byProgram": {
                    "data": [{"program": k, "count": v} for k, v in program_distribution.items()]
                }
            },
            "examAnalysis": {
                "byType": {
                    "pieChart": exam_type_pie_data,
                    "stats": [{"type": k, "count": v} for k, v in exam_type_stats.items()]
                }
            },
            "venueAnalysis": {
                "byCapacity": {
                    "pieChart": venue_capacity_data,
                    "stats": venue_capacity_stats
                }
            },
            "explorationData": {
                "rate": random.randint(30, 100),
                "dataPoints": [random.randint(30, 100) for _ in range(7)],
                "generationLevel": min(100, int((total_courses / (total_courses + 10)) * 100))
            }
        })

    except Exception as e:
        if db:
            db.close()
        print(f"Error in analysis endpoint: {str(e)}")
        return jsonify({
            "error": "An error occurred while processing the analysis",
            "details": str(e)
        }), 500

@app.route('/api/today-exams', methods=['GET'])
def get_today_exams():
    try:
        today = datetime.now().strftime("%Y-%m-%d")
        
        timetable_response = requests.get('http://localhost:5000/api/generate-optimized-timetable')
        
        if timetable_response.status_code != 200:
            return jsonify({
                "success": False,
                "error": "Failed to fetch timetable data",
                "message": "Could not retrieve timetable information"
            }), 404
        
        timetable_data = timetable_response.json()
        
        if 'timetable' not in timetable_data:
            return jsonify({
                "success": False,
                "error": "Invalid timetable format",
                "message": "Timetable data is not in expected format"
            }), 400
        
        today_exams = [exam for exam in timetable_data['timetable'] 
                      if exam.get('date') == today]
        
        return jsonify({
            "success": True,
            "timetable": today_exams,
            "date": today,
            "count": len(today_exams),
            "message": f"Found {len(today_exams)} exams for today" if today_exams else "No exams scheduled for today",
            "start_date": timetable_data.get('start_date'),
            "end_date": timetable_data.get('end_date')
        })
        
    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e),
            "message": "Error fetching today's exams"
        }), 500


@app.route('/api/course-exams/<course_id>', methods=['GET'])
def get_course_exams(course_id):
    db = None
    try:
        timetable_response = requests.get('http://localhost:5000/api/generate-timetable')
        
        if timetable_response.status_code != 200:
            return jsonify({
                "success": False,
                "error": "Failed to fetch timetable data",
                "message": "Could not retrieve timetable information"
            }), 404
        
        timetable_data = timetable_response.json()
        
        # Find all exam entries for this course (including different venue groups)
        course_exams = []
        for entry in timetable_data['timetable']:
            if entry['course_id'] == course_id:
                course_exams.append(entry)
        
        if not course_exams:
            return jsonify({
                "success": False,
                "error": "Exam not found",
                "message": f"No exam scheduled for course {course_id}"
            }), 404
        
        db = Database()
        students = db.fetch_students_by_course(course_id)
        
        exam_details = []
        for exam in course_exams:
            exam_details.append({
                "course_id": exam['course_id'],
                "course_name": exam['course_name'],
                "exam_type": exam['exam_type'],
                "venue_id": exam.get('venue_id'),
                "venue_name": exam['venue_name'],
                "venue_capacity": exam['venue_capacity'],
                "room_number": exam['room_number'],
                "day": exam['day'],
                "date": exam['date'],
                "start_time": exam['start_time'],
                "end_time": exam['end_time'],
                "venue_group": exam.get('venue_group', 1),
                "student_group_size": exam.get('student_group_size', exam['venue_capacity']),
                "students": []
            })
        
        # Assign students to venue groups
        students.sort(key=lambda x: (x['last_name'], x['first_name']))
        total_students = len(students)
        total_groups = len(course_exams)
        students_per_group = total_students // total_groups
        remainder = total_students % total_groups
        
        student_index = 0
        for i, exam in enumerate(exam_details):
            # Calculate how many students this group should get
            num_students = students_per_group + (1 if i < remainder else 0)
            group_students = students[student_index : student_index + num_students]
            
            for j, student in enumerate(group_students, 1):
                exam['students'].append({
                    "student_id": student['student_id'],
                    "first_name": student['first_name'],
                    "last_name": student['last_name'],
                    "email": student['email'],
                    "phone_number": student['phone_number'],
                    "address": student['address'],
                    "program_name": student['program_name'],
                    "year": student['year'],
                    "chair_number": j
                })
            
            student_index += num_students
        
        db.close()
        return jsonify({
            "success": True,
            "exam_details": exam_details,
            "message": f"Found exam details for course {course_id}"
        })
        
    except Exception as e:
        if db:
            db.close()
        return jsonify({
            "success": False,
            "error": str(e),
            "message": "Error fetching exam details"
        }), 500





@app.route('/api/allocate-chairs', methods=['GET'])
def allocate_chairs():
    global custom_start_date
    db = None
    try:
        if custom_start_date is None:
            return jsonify({"error": "No start date set. Please call /api/set-start-date first."}), 400

        course_id = request.args.get('course_id')
        if not course_id:
            return jsonify(error="Course ID is required"), 400

        db = Database(host='localhost', user='root', password='', database='bigdata1')

        query = """
        SELECT COUNT(DISTINCT student_id) 
        FROM students
        WHERE course_id1 = %s OR course_id2 = %s OR 
              course_id3 = %s OR course_id4 = %s OR course_id5 = %s
        """
        db.cursor.execute(query, (course_id, course_id, course_id, course_id, course_id))
        student_count = db.cursor.fetchone()[0]

        if student_count == 0:
            db.close()
            return jsonify({
                "error": f"No students registered for course {course_id}",
                "student_count": 0
            }), 400

        # Get all venues for this course (multiple venue groups)
        query = """
        SELECT v.venue_id, v.name, v.room_number, v.capacity, v.room_type
        FROM courses c
        JOIN venues v ON c.venue_id = v.venue_id
        WHERE c.course_id = %s
        """
        db.cursor.execute(query, (course_id,))
        venues = [Venue(row['venue_id'], row['name'], row['room_number'], 
                 row['capacity'], row['room_type']) for row in db.cursor.fetchall()]

        if not venues:
            db.close()
            return jsonify(error="No venues found for this course"), 404

        # Get all students for this course
        query = """
        SELECT DISTINCT student_id, first_name, last_name, email, 
               phone_number, address, program_name, year
        FROM students
        WHERE course_id1 = %s OR course_id2 = %s OR 
              course_id3 = %s OR course_id4 = %s OR course_id5 = %s
        ORDER BY last_name ASC
        """
        db.cursor.execute(query, (course_id, course_id, course_id, course_id, course_id))
        students = db.cursor.fetchall()

        # Calculate how many students should go to each venue
        total_venues = len(venues)
        students_per_venue = student_count // total_venues
        remainder = student_count % total_venues

        allocated_students = []
        student_index = 0
        
        for i, venue in enumerate(venues):
            # Calculate how many students this venue should get
            num_students = students_per_venue + (1 if i < remainder else 0)
            venue_students = students[student_index : student_index + num_students]
            
            for j, student in enumerate(venue_students, 1):
                allocated_students.append({
                    "student_id": student['student_id'],
                    "first_name": student['first_name'],
                    "last_name": student['last_name'],
                    "email": student['email'],
                    "phone_number": student['phone_number'],
                    "address": student['address'],
                    "program_name": student['program_name'],
                    "year": student['year'],
                    "course_id": course_id,
                    "exam_date": custom_start_date.strftime("%Y-%m-%d"),
                    "venue_id": venue.venue_id,
                    "venue_name": venue.combined_name,
                    "chair_number": j
                })
            
            student_index += num_students

        db.close()
        return jsonify({
            "students": allocated_students,
            "student_count": student_count,
            "venue_count": total_venues,
            "exam_date": custom_start_date.strftime("%Y-%m-%d")
        })

    except Exception as e:
        if db:
            db.close()
        notification = {
            "message": f"Error allocating chairs: {str(e)}",
            "type": "error"
        }
        requests.post('http://localhost:5000/api/notifications', json=notification)
        return jsonify({"error": str(e)}), 500
    
@app.route('/api/holidays', methods=['GET', 'POST', 'DELETE'])
def manage_holidays():
    global custom_holidays
    try:
        if request.method == 'GET':
            # Return both national holidays and custom holidays
            year = datetime.now().year
            national_holidays = get_zimbabwe_holidays(year)
            return jsonify({
                "national_holidays": national_holidays,
                "custom_holidays": list(custom_holidays) if custom_holidays else []
            })
        
        elif request.method == 'POST':
            data = request.json
            date_str = data.get('date')  # This is where date_str should be defined
            if not date_str:
                return jsonify({"error": "Date is required"}), 400
                
            try:
                # Validate and format the date string
                date = datetime.strptime(date_str, "%d/%m/%Y").strftime("%d/%m/%Y")
                if not custom_holidays:
                    custom_holidays = set()
                custom_holidays.add(date)
                return jsonify({"message": f"Holiday added: {date}", "holidays": list(custom_holidays)}), 201
            except ValueError:
                return jsonify({"error": "Invalid date format. Use DD/MM/YYYY"}), 400
        
        elif request.method == 'DELETE':
            data = request.json
            date_str = data.get('date')  # This is where date_str should be defined
            if not date_str:
                return jsonify({"error": "Date is required"}), 400
                
            try:
                date = datetime.strptime(date_str, "%d/%m/%Y").strftime("%d/%m/%Y")
                if custom_holidays and date in custom_holidays:
                    custom_holidays.remove(date)
                    return jsonify({"message": f"Holiday removed: {date}", "holidays": list(custom_holidays)})
                return jsonify({"error": "Date not found in custom holidays"}), 404
            except ValueError:
                return jsonify({"error": "Invalid date format. Use DD/MM/YYYY"}), 400
    
    except Exception as e:
        return jsonify({"error": str(e)}), 500
@app.route('/api/instructor-availability', methods=['GET', 'POST'])
def instructor_availability():
    db = None
    try:
        db = Database()
        
        if request.method == 'GET':
            # Get all instructor unavailability records
            db.cursor.execute("""
                SELECT ia.id, ia.instructor_id, i.first_name, i.last_name, 
                       ia.unavailable_date, ia.reason
                FROM instructor_availability ia
                JOIN instructors i ON ia.instructor_id = i.instructor_id
                ORDER BY ia.unavailable_date
            """)
            records = db.cursor.fetchall()
            return jsonify(records)
        
        elif request.method == 'POST':
            # Add new unavailability record
            data = request.json
            instructor_id = data.get('instructor_id')
            date_str = data.get('unavailable_date')
            reason = data.get('reason', '')
            
            if not instructor_id or not date_str:
                return jsonify({"error": "Instructor ID and date are required"}), 400
                
            try:
                # Validate instructor exists
                db.cursor.execute("SELECT instructor_id FROM instructors WHERE instructor_id = %s", (instructor_id,))
                if not db.cursor.fetchone():
                    return jsonify({"error": "Instructor not found"}), 404
                
                date = datetime.strptime(date_str, "%Y-%m-%d").date()
                
                # Check for duplicate entry
                db.cursor.execute("""
                    SELECT id FROM instructor_availability 
                    WHERE instructor_id = %s AND unavailable_date = %s
                """, (instructor_id, date))
                if db.cursor.fetchone():
                    return jsonify({"error": "Unavailability record already exists for this date"}), 400
                
                # Insert record
                db.cursor.execute("""
                    INSERT INTO instructor_availability 
                    (instructor_id, unavailable_date, reason)
                    VALUES (%s, %s, %s)
                """, (instructor_id, date, reason))
                db.connection.commit()
                
                return jsonify({
                    "message": "Unavailability record added",
                    "id": db.cursor.lastrowid
                }), 201
                
            except ValueError:
                return jsonify({"error": "Invalid date format. Use YYYY-MM-DD"}), 400
    
    except Exception as e:
        if db:
            db.connection.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        if db:
            db.close()
            
@app.route('/api/instructor-availability/<int:id>', methods=['DELETE'])
def delete_instructor_availability(id):
    db = None
    try:
        db = Database()
        db.cursor.execute("DELETE FROM instructor_availability WHERE id = %s", (id,))
        if db.cursor.rowcount == 0:
            return jsonify({"error": "Record not found"}), 404
        db.connection.commit()
        return jsonify({"message": "Record deleted"})
    except Exception as e:
        if db:
            db.connection.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        if db:
            db.close()  
            
'''
@app.route('/api/generate-optimized-timetable', methods=['GET'])
def generate_optimized_timetable():
    global custom_start_date, timetable_cache
    db = None
    try:
        if custom_start_date is None:
            return jsonify({"error": "No start date set. Call /api/set-start-date first."}), 400

        # Get optional instructor_id parameter
        instructor_id = request.args.get('instructor_id')
        
        db = Database()
        
        # Fetch all necessary data
        courses_data = db.fetch_courses()
        venues_data = db.fetch_venues()
        students_data = db.fetch_students()
        student_counts = db.count_students_per_course()
        instructors = {instructor['instructor_id']: f"{instructor['first_name']} {instructor['last_name']}" 
                      for instructor in db.fetch_instructors()}

        # Calculate input sizes for complexity analysis
        num_courses = len(courses_data)
        num_venues = len(venues_data)
        num_students = len(students_data)
        num_instructors = len(instructors)
        
        # Prepare courses list
        courses = []
        for course in courses_data:
            count_info = student_counts.get(course['course_id'], {'student_count': 0})
            if count_info['student_count'] > 0:
                courses.append(Course(
                    course_id=course['course_id'],
                    course_name=course['course_name'],
                    department=course['department'],
                    exam_type=course['exam_type'],
                    instructor_id=course['instructor_id'],
                    duration=course['duration'],
                    description=course['description'],
                    student_count=count_info['student_count']
                ))

        # Prepare venues list
        venues = [Venue(v['venue_id'], v['name'], v['room_number'], 
                       v['capacity'], v['room_type']) for v in venues_data]

        # Get holidays
        holidays = get_zimbabwe_holidays(custom_start_date.year)

        # Complexity calculations
        algorithm_complexity = {
            "input_size": {
                "courses": num_courses,
                "venues": num_venues,
                "students": num_students,
                "instructors": num_instructors,
                "days_in_period": 7,
                "time_slots": 4
            },
            "algorithms": {
                "timetable_generator": {
                    "approach": "Constraint-based scheduling with backtracking",
                    "time_complexity": f"O(C*V*D*T) = O({num_courses}*{num_venues}*7*4) = O({num_courses*num_venues*7*4})",
                    "space_complexity": f"O(C+V+S) = O({num_courses}+{num_venues}+{num_students})",
                    "description": "C=courses, V=venues, D=days, T=time slots, S=students"
                },
                "genetic_algorithm": {
                    "approach": "Evolutionary optimization with tournament selection",
                    "time_complexity": f"O(G*P*C²) = O(10*5*{num_courses}²) = O({10*5*num_courses*num_courses})",
                    "space_complexity": f"O(P*C) = O(5*{num_courses})",
                    "description": "G=generations, P=population size, C=courses"
                },
                "hill_climbing": {
                    "approach": "Local search with neighbor generation",
                    "time_complexity": f"O(I*C²) = O(10*{num_courses}²) = O({10*num_courses*num_courses})",
                    "space_complexity": f"O(C) = O({num_courses})",
                    "description": "I=iterations, C=courses"
                }
            },
            "total_operations": {
                "estimate": num_courses*num_venues*7*4 + 10*5*num_courses*num_courses + 10*num_courses*num_courses,
                "description": "Sum of operations from all algorithms"
            }
        }

        # Initialize timetable generator
        timetable_generator = TimetableGenerator(courses, venues, holidays)
        start_date = custom_start_date
        end_date = start_date + timedelta(days=7)

        # Generate initial timetable and measure performance
        generation_start = time.time()
        result = timetable_generator.generate_timetable(start_date, end_date)
        initial_timetable = timetable_generator.timetable
        generation_time = time.time() - generation_start
        
        # Update complexity with actual measurements
        algorithm_complexity["algorithms"]["timetable_generator"].update({
            "actual_time_seconds": round(generation_time, 3),
            "operations_per_second": f"{(num_courses*num_venues*7*4)/generation_time:,.0f}" if generation_time > 0 else "N/A",
            "status": "success" if result.get("success") else "failed"
        })

        if not result.get("success"):
            db.close()
            return jsonify({
                "success": False,
                "error": result.get("message"),
                "algorithm_complexity": algorithm_complexity,
                "timetable": [],
                "execution_time": round(generation_time, 3)
            }), 400

        # Run genetic algorithm and measure performance
        ga_start = time.time()
        ga = GeneticAlgorithm(initial_timetable, timetable_generator, start_date, end_date)
        best_timetable = ga.run(generations=10)
        ga_time = time.time() - ga_start
        
        # Update GA complexity info
        algorithm_complexity["algorithms"]["genetic_algorithm"].update({
            "actual_time_seconds": round(ga_time, 3),
            "operations_per_second": f"{(10*5*num_courses*num_courses)/ga_time:,.0f}" if ga_time > 0 else "N/A",
            "status": "success"
        })

        # Run hill climbing and measure performance
        hc_start = time.time()
        hc_optimizer = HillClimbingOptimizer(
            best_timetable,
            timetable_generator.student_course_map,
            venues,
            courses,
            max_iterations=10
        )
        best_timetable = hc_optimizer.optimize()
        hc_time = time.time() - hc_start
        
        # Update HC complexity info
        algorithm_complexity["algorithms"]["hill_climbing"].update({
            "actual_time_seconds": round(hc_time, 3),
            "operations_per_second": f"{(10*num_courses*num_courses)/hc_time:,.0f}" if hc_time > 0 else "N/A",
            "status": "success"
        })

        # Format the optimized timetable
        formatted_timetable = []
        combined_course_ids = set()
        split_course_ids = set()
        regular_course_ids = set()

        # 1. First add all combined courses exactly as they were in initial timetable
        for entry in initial_timetable:
            if entry.is_combined and entry.is_primary:
                combined_course_ids.add(entry.course.course_id)
                for c in entry.combined_courses:
                    combined_course_ids.add(c.course_id)

                formatted_timetable.append({
                    "course_id": entry.course.course_id,
                    "course_name": entry.course.course_name,
                    "department": entry.course.department,
                    "exam_type": entry.course.exam_type,
                    "instructor_id": entry.course.instructor_id,
                    "instructor_name": instructors.get(entry.course.instructor_id, "Unknown"),
                    "duration": entry.course.duration,
                    "student_count": entry.course.student_count,
                    "venue_id": entry.venue.venue_id,
                    "venue_name": entry.venue.combined_name,
                    "venue_capacity": entry.venue.capacity,
                    "room_number": entry.venue.room_number,
                    "day": entry.day,
                    "date": entry.date,
                    "start_time": entry.start_time,
                    "end_time": entry.end_time,
                    "venue_group": entry.venue_group,
                    "student_group_size": entry.course.student_count,
                    "combined_courses": [c.course_id for c in entry.combined_courses],
                    "is_combined": True,
                    "is_primary": True,
                    "optimization_note": "Preserved combined course from initial timetable"
                })

        # 2. Handle split courses (courses divided across multiple venues)
        for entry in best_timetable:
            if entry.course.course_id in combined_course_ids:
                continue
                
            # Check if this is a split course
            same_course_entries = [e for e in best_timetable if e.course.course_id == entry.course.course_id]
            if len(same_course_entries) > 1:
                split_course_ids.add(entry.course.course_id)
                total_students = sum(e.course.student_count for e in same_course_entries)
                
                formatted_timetable.append({
                    "course_id": entry.course.course_id,
                    "course_name": entry.course.course_name,
                    "department": entry.course.department,
                    "exam_type": entry.course.exam_type,
                    "instructor_id": entry.course.instructor_id,
                    "instructor_name": instructors.get(entry.course.instructor_id, "Unknown"),
                    "duration": entry.course.duration,
                    "student_count": total_students,
                    "venue_id": entry.venue.venue_id,
                    "venue_name": entry.venue.combined_name,
                    "venue_capacity": entry.venue.capacity,
                    "room_number": entry.venue.room_number,
                    "day": entry.day,
                    "date": entry.date,
                    "start_time": entry.start_time,
                    "end_time": entry.end_time,
                    "venue_group": entry.venue_group,
                    "student_group_size": entry.course.student_count,
                    "combined_courses": [],
                    "is_combined": False,
                    "is_split": True,
                    "split_group": f"{entry.venue_group}/{len(same_course_entries)}",
                    "optimization_note": "Optimized split course"
                })
            else:
                regular_course_ids.add(entry.course.course_id)
                formatted_timetable.append({
                    "course_id": entry.course.course_id,
                    "course_name": entry.course.course_name,
                    "department": entry.course.department,
                    "exam_type": entry.course.exam_type,
                    "instructor_id": entry.course.instructor_id,
                    "instructor_name": instructors.get(entry.course.instructor_id, "Unknown"),
                    "duration": entry.course.duration,
                    "student_count": entry.course.student_count,
                    "venue_id": entry.venue.venue_id,
                    "venue_name": entry.venue.combined_name,
                    "venue_capacity": entry.venue.capacity,
                    "room_number": entry.venue.room_number,
                    "day": entry.day,
                    "date": entry.date,
                    "start_time": entry.start_time,
                    "end_time": entry.end_time,
                    "venue_group": 1,
                    "student_group_size": entry.course.student_count,
                    "combined_courses": [],
                    "is_combined": False,
                    "is_split": False,
                    "optimization_note": "Optimized regular course"
                })

        # Generate student timetables
        ga.allocate_chairs_for_best(best_timetable)
        student_timetables_data = ga.format_student_timetables()

        # Calculate optimization metrics
        initial_metrics = ga.evaluate_timetable(initial_timetable)
        final_metrics = ga.evaluate_timetable(best_timetable)
        
        optimization_metrics = {
            "initial_conflicts": initial_metrics['total_conflicts'],
            "final_conflicts": final_metrics['total_conflicts'],
            "conflict_reduction": initial_metrics['total_conflicts'] - final_metrics['total_conflicts'],
            "avg_utilization_improvement": f"{(final_metrics['avg_utilization'] - initial_metrics['avg_utilization']) * 100:.1f}%",
            "venues_used": final_metrics['num_venues'],
            "unscheduled_courses": final_metrics['unscheduled_courses'],
            "combined_courses_count": len(combined_course_ids),
            "split_courses_count": len(split_course_ids),
            "regular_courses_count": len(regular_course_ids)
        }

        # Create instructor timetable if requested
        instructor_timetable = []
        if instructor_id:
            instructor_name = instructors.get(int(instructor_id), "Unknown Instructor")
            instructor_timetable = [
                exam for exam in formatted_timetable 
                if str(exam['instructor_id']) == str(instructor_id)
            ]
            instructor_timetable.sort(key=lambda x: (x['date'], x['start_time']))

        db.close()
        timetable_cache = {
            "data": formatted_timetable,
            "timestamp": datetime.now()
        }
        
        total_time = generation_time + ga_time + hc_time
        
        response_data = {
            "success": True,
            "timetable": formatted_timetable,
            "student_timetables": student_timetables_data,
            "optimization_metrics": optimization_metrics,
            "algorithm_complexity": algorithm_complexity,
            "execution_times": {
                "timetable_generation": f"{generation_time:.3f} seconds",
                "genetic_algorithm": f"{ga_time:.3f} seconds",
                "hill_climbing": f"{hc_time:.3f} seconds",
                "total": f"{total_time:.3f} seconds"
            },
            "course_types": {
                "combined": len(combined_course_ids),
                "split": len(split_course_ids),
                "regular": len(regular_course_ids)
            },
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": end_date.strftime("%Y-%m-%d"),
            "message": "Optimized timetable generated successfully",
            "cached": True
        }
        
        if instructor_id:
            response_data["instructor_timetable"] = {
                "instructor_id": instructor_id,
                "instructor_name": instructor_name,
                "exams": instructor_timetable,
                "exam_count": len(instructor_timetable)
            }
        
        return jsonify(response_data)
        
    except Exception as e:
        if db:
            db.close()
        return jsonify({
            "success": False,
            "error": str(e),
            "message": "Error during timetable optimization",
            "traceback": traceback.format_exc()
        }), 500
'''            
@app.route('/api/generate-optimized-timetable', methods=['GET'])
def generate_optimized_timetable():
    global custom_start_date, timetable_cache
    db = None
    try:
        if custom_start_date is None:
            return jsonify({"error": "No start date set. Call /api/set-start-date first."}), 400

        # Get optional instructor_id parameter
        instructor_id = request.args.get('instructor_id')
        
        db = Database()
        courses_data = db.fetch_courses()
        student_counts = db.count_students_per_course()
        
        courses = []
        for course in courses_data:
            count_info = student_counts.get(course['course_id'], {'student_count': 0})
            if count_info['student_count'] > 0:
                courses.append(Course(
                    course_id=course['course_id'],
                    course_name=course['course_name'],
                    department=course['department'],
                    exam_type=course['exam_type'],
                    instructor_id=course['instructor_id'],
                    duration=course['duration'],
                    description=course['description'],
                    student_count=count_info['student_count']
                ))

        venues_data = db.fetch_venues()
        venues = [Venue(v['venue_id'], v['name'], v['room_number'], 
                 v['capacity'], v['room_type']) for v in venues_data]

        holidays = get_zimbabwe_holidays(custom_start_date.year)
        timetable_generator = TimetableGenerator(courses, venues, holidays)
        start_date = custom_start_date
        end_date = start_date + timedelta(days=7)

        result = timetable_generator.generate_timetable(start_date, end_date)
        initial_timetable = timetable_generator.timetable
        
        # Create sets to track different types of courses
        combined_course_ids = set()
        split_course_ids = set()
        regular_course_ids = set()
        
        # Identify combined courses and split courses
        for entry in initial_timetable:
            if entry.is_combined and entry.is_primary:
                combined_course_ids.add(entry.course.course_id)
                for c in entry.combined_courses:
                    combined_course_ids.add(c.course_id)
            elif len([e for e in initial_timetable if e.course.course_id == entry.course.course_id]) > 1:
                split_course_ids.add(entry.course.course_id)
            else:
                regular_course_ids.add(entry.course.course_id)

        # Run genetic algorithm with constraints to preserve combined and split courses
        ga = GeneticAlgorithm(initial_timetable, timetable_generator, start_date, end_date)
        best_timetable = ga.run(generations=10)

        # Format the optimized timetable with proper handling of all course types
        formatted_timetable = []
        instructors = {instructor['instructor_id']: f"{instructor['first_name']} {instructor['last_name']}" 
                      for instructor in db.fetch_instructors()}

        # 1. First add all combined courses exactly as they were in initial timetable
        for entry in initial_timetable:
            if entry.is_combined and entry.is_primary:
                # Add primary course entry
                formatted_timetable.append({
                    "course_id": entry.course.course_id,
                    "course_name": entry.course.course_name,
                    "department": entry.course.department,
                    "exam_type": entry.course.exam_type,
                    "instructor_id": entry.course.instructor_id,
                    "instructor_name": instructors.get(entry.course.instructor_id, "Unknown"),
                    "duration": entry.course.duration,
                    "student_count": entry.course.student_count,
                    "venue_id": entry.venue.venue_id,
                    "venue_name": entry.venue.combined_name,
                    "venue_capacity": entry.venue.capacity,
                    "room_number": entry.venue.room_number,
                    "day": entry.day,
                    "date": entry.date,
                    "start_time": entry.start_time,
                    "end_time": entry.end_time,
                    "venue_group": entry.venue_group,
                    "student_group_size": entry.course.student_count,
                    "combined_courses": [c.course_id for c in entry.combined_courses],
                    "is_combined": True,
                    "is_primary": True,
                    "optimization_note": "Preserved combined course from initial timetable"
                })
                
                # Add entries for each combined course
                for combined_course in entry.combined_courses:
                    formatted_timetable.append({
                        "course_id": combined_course.course_id,
                        "course_name": combined_course.course_name,
                        "department": combined_course.department,
                        "exam_type": combined_course.exam_type,
                        "instructor_id": combined_course.instructor_id,
                        "instructor_name": instructors.get(combined_course.instructor_id, "Unknown"),
                        "duration": combined_course.duration,
                        "student_count": combined_course.student_count,
                        "venue_id": entry.venue.venue_id,
                        "venue_name": entry.venue.combined_name,
                        "venue_capacity": entry.venue.capacity,
                        "room_number": entry.venue.room_number,
                        "day": entry.day,
                        "date": entry.date,
                        "start_time": entry.start_time,
                        "end_time": entry.end_time,
                        "venue_group": entry.venue_group,
                        "student_group_size": combined_course.student_count,
                        "combined_courses": [entry.course.course_id] + [c.course_id for c in entry.combined_courses if c != combined_course],
                        "is_combined": True,
                        "is_primary": False,
                        "optimization_note": "Preserved combined course from initial timetable"
                    })

        # 2. Handle split courses (courses divided across multiple venues)
        for course_id in split_course_ids:
            # Get all entries for this split course from best timetable
            split_entries = [e for e in best_timetable if e.course.course_id == course_id]
            
            if not split_entries:
                continue
                
            # Calculate total students across all venues
            total_students = sum(e.course.student_count for e in split_entries)
            
            # Get course details from first entry (same for all)
            first_entry = split_entries[0]
            course = first_entry.course
            
            # Add each venue group with proper student distribution
            for entry in split_entries:
                # Find how many students are in this venue group
                group_size = entry.course.student_count
                
                formatted_timetable.append({
                    "course_id": course.course_id,
                    "course_name": course.course_name,
                    "department": course.department,
                    "exam_type": course.exam_type,
                    "instructor_id": course.instructor_id,
                    "instructor_name": instructors.get(course.instructor_id, "Unknown"),
                    "duration": course.duration,
                    "student_count": total_students,  # Show total course enrollment
                    "venue_id": entry.venue.venue_id,
                    "venue_name": entry.venue.combined_name,
                    "venue_capacity": entry.venue.capacity,
                    "room_number": entry.venue.room_number,
                    "day": entry.day,
                    "date": entry.date,
                    "start_time": entry.start_time,
                    "end_time": entry.end_time,
                    "venue_group": entry.venue_group,
                    "student_group_size": group_size,  # Show actual students in this venue
                    "combined_courses": [],
                    "is_combined": False,
                    "is_split": True,
                    "split_group": f"{entry.venue_group}/{len(split_entries)}",
                    "optimization_note": f"Split course - Group {entry.venue_group} of {len(split_entries)}"
                })

        # 3. Add regular non-combined, non-split courses from the best timetable
        for entry in best_timetable:
            if (entry.course.course_id in combined_course_ids or 
                entry.course.course_id in split_course_ids):
                continue  # Skip already processed courses
                
            formatted_timetable.append({
                "course_id": entry.course.course_id,
                "course_name": entry.course.course_name,
                "department": entry.course.department,
                "exam_type": entry.course.exam_type,
                "instructor_id": entry.course.instructor_id,
                "instructor_name": instructors.get(entry.course.instructor_id, "Unknown"),
                "duration": entry.course.duration,
                "student_count": entry.course.student_count,
                "venue_id": entry.venue.venue_id,
                "venue_name": entry.venue.combined_name,
                "venue_capacity": entry.venue.capacity,
                "room_number": entry.venue.room_number,
                "day": entry.day,
                "date": entry.date,
                "start_time": entry.start_time,
                "end_time": entry.end_time,
                "venue_group": 1,  # Single group for non-split courses
                "student_group_size": entry.course.student_count,
                "combined_courses": [],
                "is_combined": False,
                "is_split": False,
                "optimization_note": "Optimized by genetic algorithm"
            })

        # Generate student timetables with proper handling of all course types
        ga.allocate_chairs_for_best(best_timetable)
        student_timetables_data = {}
        
        # Create a mapping of course_id to course details from formatted_timetable
        course_details_map = {course['course_id']: course for course in formatted_timetable}
        
        for student_id, student in ga.student_timetables.items():
            student_exams = []
            for exam in student.exam_schedule:
                # Get basic course details from the map
                course_details = course_details_map.get(exam['course_id'], {})
                
                # Create exam entry with all necessary info
                student_exam = {
                    "course_id": exam['course_id'],
                    "course_name": course_details.get('course_name', exam['course_name']),
                    "exam_type": course_details.get('exam_type', exam['exam_type']),
                    "venue": exam['venue'],
                    "room_number": exam['room_number'],
                    "day": exam['day'],
                    "date": exam['date'],
                    "start_time": exam['start_time'],
                    "end_time": exam['end_time'],
                    "chair_number": exam['chair_number'],
                    "venue_group": exam['venue_group'],
                    "combined_courses": exam['combined_courses'],
                    "is_combined": course_details.get('is_combined', False),
                    "is_split": course_details.get('is_split', False),
                    "split_group": course_details.get('split_group', '')
                }
                student_exams.append(student_exam)
            
            student_timetables_data[student_id] = {
                "student_id": student.student_id,
                "name": f"{student.first_name} {student.last_name}",
                "program": student.program_name,
                "year": student.year,
                "exams": sorted(student_exams, key=lambda x: (x['date'], x['start_time']))
            }

        # Calculate optimization metrics
        initial_metrics = ga.evaluate_timetable(initial_timetable)
        final_metrics = ga.evaluate_timetable(best_timetable)
        
        optimization_metrics = {
            "initial_conflicts": initial_metrics['total_conflicts'],
            "final_conflicts": final_metrics['total_conflicts'],
            "conflict_reduction": initial_metrics['total_conflicts'] - final_metrics['total_conflicts'],
            "avg_utilization_improvement": f"{(final_metrics['avg_utilization'] - initial_metrics['avg_utilization']) * 100:.1f}%",
            "venues_used": final_metrics['num_venues'],
            "unscheduled_courses": final_metrics['unscheduled_courses'],
            "combined_courses_count": len(combined_course_ids),
            "split_courses_count": len(split_course_ids)
        }

        # Create instructor timetable if instructor_id is provided
        instructor_timetable = []
        if instructor_id:
            instructor_name = instructors.get(int(instructor_id), "Unknown Instructor")
            instructor_timetable = [
                exam for exam in formatted_timetable 
                if str(exam['instructor_id']) == str(instructor_id)
            ]
            
            # Sort by date and time
            instructor_timetable.sort(key=lambda x: (x['date'], x['start_time']))

        db.close()
        timetable_cache = {
            "data": formatted_timetable,
            "timestamp": datetime.now()
        }
        
        response_data = {
            "success": True,
            "timetable": formatted_timetable,
            "student_timetables": student_timetables_data,
            "optimization_metrics": optimization_metrics,
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": end_date.strftime("%Y-%m-%d"),
            "course_types": {
                "combined": len(combined_course_ids),
                "split": len(split_course_ids),
                "regular": len(regular_course_ids)
            },
            "message": "Optimized timetable generated with proper handling of all course types",
            "cached": True
        }
           
        # Add instructor timetable if requested
        if instructor_id:
            response_data["instructor_timetable"] = {
                "instructor_id": instructor_id,
                "instructor_name": instructor_name,
                "exams": instructor_timetable,
                "exam_count": len(instructor_timetable)
            }
        
        return jsonify(response_data)
        
    except Exception as e:
        if db:
            db.close()
        return jsonify({
            "success": False,
            "error": str(e),
            "message": "Error during timetable optimization",
            "traceback": traceback.format_exc()
        }), 500 


@app.route('/api/save-student-timetable', methods=['POST'])
def save_student_timetable():
    db = None
    try:
        data = request.json
        student_timetables = data.get('student_timetables', [])
        
        if not student_timetables:
            return jsonify({"success": False, "error": "No student timetables provided"}), 400

        db = Database()
        
        # First clear existing timetable data
        db.cursor.execute("DELETE FROM student_timetable")
        db.cursor.execute("DELETE FROM student_examsid")
        
        # Insert new timetable data
        for student in student_timetables:
            # Save basic student timetable info
            db.cursor.execute("""
                INSERT INTO student_timetable 
                (student_id, first_name, last_name, email, phone_number, 
                 program_name, year, last_updated)
                VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                ON DUPLICATE KEY UPDATE
                first_name = VALUES(first_name),
                last_name = VALUES(last_name),
                email = VALUES(email),
                phone_number = VALUES(phone_number),
                program_name = VALUES(program_name),
                year = VALUES(year),
                last_updated = NOW()
            """, (
                student['student_id'],
                student.get('first_name', ''),
                student.get('last_name', ''),
                student.get('email', ''),
                student.get('phone_number', ''),
                student.get('program_name', ''),
                student.get('year', '')
            ))
            
            # Save each exam for the student
            for exam in student.get('exams', []):
                db.cursor.execute("""
                    INSERT INTO student_examsid
                    (student_id, course_id, course_name, exam_type, 
                     venue_name, room_number, exam_date, day, 
                     start_time, end_time, chair_number, venue_group)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    student['student_id'],
                    exam['course_id'],
                    exam['course_name'],
                    exam['exam_type'],
                    exam['venue'],
                    exam.get('room_number', ''),
                    exam['date'],
                    exam['day'],
                    exam['start_time'],
                    exam['end_time'],
                    exam.get('chair_number', 0),
                    exam.get('venue_group', 1)
                ))
        
        db.connection.commit()
        return jsonify({
            "success": True,
            "message": f"Saved {len(student_timetables)} student timetable",
            "students_saved": len(student_timetables),
            "exams_saved": sum(len(s.get('exams', [])) for s in student_timetables)
        })
        
    except Exception as e:
        if db:
            db.connection.rollback()
        return jsonify({
            "success": False,
            "error": str(e),
            "message": "Failed to save student timetables"
        }), 500
    finally:
        if db:
            db.close()
        
def send_email(recipient, subject, body):
    try:
        # Email configuration - replace with your actual SMTP details
        sender_email = "cmwanandimai10@gmail.com"
        sender_password = "mljl kekf gjee lqmh"  # Use an app-specific password for security
        
        # Create message
        msg = MIMEText(body)
        msg['Subject'] = subject
        msg['From'] = sender_email
        msg['To'] = recipient

        # Send email
        with smtplib.SMTP('smtp.gmail.com', 587) as server:  # Using Gmail SMTP
            server.starttls()
            server.login(sender_email, sender_password)
            server.sendmail(sender_email, recipient, msg.as_string())
        return True
    except Exception as e:
        print(f"Error sending email to {recipient}: {str(e)}")
        return False

@app.route('/api/send-student-timetables', methods=['POST'])
def send_student_timetables():
    db = None
    try:
        # Get the existing timetable data from the request body
        data = request.json
        if not data or 'students' not in data:
            return jsonify({
                "success": False,
                "error": "Student timetable data is required in the request body"
            }), 400

        student_timetables = data['students']
        if not student_timetables:
            return jsonify({
                "success": False,
                "error": "No student timetables provided"
            }), 400

        db = Database()
        
        # Prepare email statistics
        stats = {
            "total_students": len(student_timetables),
            "emails_sent": 0,
            "emails_failed": 0,
            "failed_details": []
        }

        # Send emails to each student
        for student_data in student_timetables:
            student_id = student_data['student_id']
            try:
                # Get student email from database
                query = "SELECT email FROM students WHERE student_id = %s"
                db.cursor.execute(query, (student_id,))
                student = db.cursor.fetchone()
                
                if not student or not student['email']:
                    stats['emails_failed'] += 1
                    stats['failed_details'].append({
                        "student_id": student_id,
                        "error": "No email address found"
                    })
                    continue
                
                # Format email
                subject = f"Exam Timetable - {student_data['name']}"
                
                table = PrettyTable()
                table.field_names = ["Date", "Day", "Time", "Course", "Venue", "Chair"]
                table.align = "l"
                
                for exam in student_data['exams']:
                    table.add_row([
                        exam['date'],
                        exam['day'],
                        f"{exam['start_time']} - {exam['end_time']}",
                        exam['course_name'],
                        f"{exam['venue']} (Room {exam['room_number']})",
                        exam['chair_number']
                    ])
                
                body = f"""Dear {student_data['name']},

Here is your personalized exam timetable:

{table}

Important Notes:
1. Please arrive at least 30 minutes before each examt
2. Bring your student ID and required stationery
3. Follow all exam regulations

If you notice any issues with your timetable, please contact the exams office immediately.

Best regards,
Examinations Office
"""
                # Send email
                if send_email(student['email'], subject, body):
                    stats['emails_sent'] += 1
                else:
                    stats['emails_failed'] += 1
                    stats['failed_details'].append({
                        "student_id": student_id,
                        "email": student['email'],
                        "error": "Email sending failed"
                    })
                    
            except Exception as e:
                stats['emails_failed'] += 1
                stats['failed_details'].append({
                    "student_id": student_id,
                    "error": str(e)
                })
        
        db.close()
        
        return jsonify({
            "success": True,
            "message": "Email sending completed",
            "stats": stats
        }), 200
        
    except Exception as e:
        if db:
            db.close()
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500
        
# Add this at the top with other global variables
timetable_cache = {
    "data": None,
    "timestamp": None
}
@app.route('/api/instructors/timetables', methods=['POST'])
def handle_instructor_timetables():
    try:
        data = request.get_json()
        if not data:
            return jsonify({"success": False, "error": "No data provided"}), 400

        # Get timetable data from request or cache
        formatted_timetable = data.get('timetable')
        instructor_ids = data.get('instructor_ids', [])
        
        if not formatted_timetable:
            return jsonify({"success": False, "error": "Timetable data is required"}), 400

        db = Database()
        instructors = db.fetch_instructors_with_email()
        
        # Filter instructors if specific IDs were requested
        if instructor_ids:
            instructors = [i for i in instructors if i['instructor_id'] in instructor_ids]

        stats = {
            "total_instructors": len(instructors),
            "emails_sent": 0,
            "emails_failed": 0,
            "failed_details": []
        }

        # Group exams by instructor
        instructor_exams = defaultdict(list)
        for entry in formatted_timetable:
            instructor_id = entry['instructor_id']
            instructor_exams[instructor_id].append(entry)

        for instructor in instructors:
            instructor_id = instructor['instructor_id']
            exams = instructor_exams.get(instructor_id, [])
            
            if not exams:
                continue

            try:
                # Format email
                subject = f"Exam Schedule - {instructor['first_name']} {instructor['last_name']}"
                body = format_instructor_email(instructor, exams)
                
                # Send email
                if send_email(instructor['email'], subject, body):
                    stats['emails_sent'] += 1
                else:
                    raise Exception("Email sending failed")
                    
            except Exception as e:
                stats['emails_failed'] += 1
                stats['failed_details'].append({
                    "instructor_id": instructor_id,
                    "name": f"{instructor['first_name']} {instructor['last_name']}",
                    "email": instructor['email'],
                    "error": str(e)
                })

        return jsonify({
            "success": True,
            "message": "Email sending completed",
            "stats": stats
        })

    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500
        
def format_instructor_email(instructor, exams):
    table = PrettyTable()
    table.field_names = ["Date", "Day", "Time", "Course", "Venue", "Type"]
    table.align = "l"
    
    for exam in sorted(exams, key=lambda x: (x['date'], x['start_time'])):
        table.add_row([
            exam['date'],
            exam['day'],
            f"{exam['start_time']} - {exam['end_time']}",
            f"{exam['course_name']} ({exam['course_id']})",
            exam['venue_name'],
            exam['exam_type']
        ])
    
    return f"""Dear {instructor['first_name']} {instructor['last_name']},

Here is your exam invigilation schedule:

{table}

Important Notes:
1. Please arrive at least 30 minutes before each exam
2. Bring your staff ID
3. Review exam regulations beforehand

Best regards,
Examinations Office
"""

def _get_instructor_timetables():
    """Helper function to get instructor timetables"""
    db = None
    try:
        db = Database()
        
        # Check if we have cached data (within last 5 minutes)
        cached_data = None
        if timetable_cache['data'] and timetable_cache['timestamp']:
            if (datetime.now() - timetable_cache['timestamp']).total_seconds() < 300:  # 5 minutes
                cached_data = timetable_cache['data']
        
        # Get timetable data from request body or cache
        if request.method == 'POST':
            data = request.json
            if not data or 'timetable' not in data:
                return jsonify({"error": "Timetable data is required"}), 400
            formatted_timetable = data['timetable']
        elif cached_data:
            formatted_timetable = cached_data
        else:
            return jsonify({
                "error": "No timetable data available. Either POST data or ensure /api/generate-optimized-timetable was called recently"
            }), 400
            
        # Get instructors with emails
        instructors = db.fetch_instructors_with_email()
        instructor_timetables = defaultdict(list)

        # Group exams by instructor
        for entry in formatted_timetable:
            instructor_id = entry['instructor_id']
            instructor_timetables[instructor_id].append(entry)

        # Prepare response
        result = []
        for instructor in instructors:
            instructor_id = instructor['instructor_id']
            if instructor_id in instructor_timetables:
                result.append({
                    'instructor_id': instructor_id,
                    'name': f"{instructor['first_name']} {instructor['last_name']}",
                    'email': instructor['email'],
                    'exams': sorted(instructor_timetables[instructor_id], 
                                key=lambda x: (x['date'], x['start_time'])),
                    'exam_count': len(instructor_timetables[instructor_id])
                })
        
        db.close()
        return jsonify({
            "success": True, 
            "instructors": result,
            "processed_at": datetime.now().isoformat(),
            "source": "POST data" if request.method == 'POST' else "cache"
        })
    
    except Exception as e:
        if db:
            db.close()
        return jsonify({
            "success": False, 
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500

def _send_instructor_timetables():
    """Helper function to send timetables to instructors"""
    db = None
    try:
        db = Database()
        
        # Check cache first
        cached_data = None
        if timetable_cache['data'] and timetable_cache['timestamp']:
            if (datetime.now() - timetable_cache['timestamp']).total_seconds() < 300:  # 5 minutes
                cached_data = timetable_cache['data']
        
        # Get the request data
        data = request.json
        if not data:
            return jsonify({"error": "Request data is required"}), 400
            
        # Get timetable from request or cache
        if 'timetable' in data:
            formatted_timetable = data['timetable']
        elif cached_data:
            formatted_timetable = cached_data
        else:
            return jsonify({
                "error": "No timetable data available. Either provide timetable in request or ensure /api/generate-optimized-timetable was called recently"
            }), 400
            
        instructor_ids = data.get('instructor_ids', [])  # Empty list means all instructors
        
        # Get instructors with emails
        instructors = db.fetch_instructors_with_email()
        instructor_timetables = defaultdict(list)

        # Group exams by instructor
        for entry in formatted_timetable:
            instructor_id = entry['instructor_id']
            instructor_timetables[instructor_id].append(entry)

        # Prepare email statistics
        stats = {
            "total_instructors": len(instructors),
            "emails_sent": 0,
            "emails_failed": 0,
            "failed_details": []
        }

        # Send emails
        for instructor in instructors:
            instructor_id = instructor['instructor_id']
            # Skip if specific instructors were requested and this isn't one of them
            if instructor_ids and instructor_id not in instructor_ids:
                continue
                
            if instructor_id in instructor_timetables:
                # Format the email
                instructor_name = f"{instructor['first_name']} {instructor['last_name']}"
                subject = f"Exam Schedule Notification - {instructor_name}"
                
                # Create pretty table for email body
                table = PrettyTable()
                table.field_names = ["Date", "Day", "Time", "Course", "Venue", "Type"]
                table.align = "l"
                
                for exam in sorted(instructor_timetables[instructor_id], 
                                 key=lambda x: (x['date'], x['start_time'])):
                    table.add_row([
                        exam['date'],
                        exam['day'],
                        f"{exam['start_time']} - {exam['end_time']}",
                        f"{exam['course_name']} ({exam['course_id']})",
                        exam['venue_name'],
                        exam['exam_type']
                    ])
                
                body = f"""Dear {instructor_name},

Here is your exam invigilation schedule:

{table}

Important Notes:
1. Please arrive at least 30 minutes before each exam
2. Bring your staff ID
3. Review exam regulations beforehand

If you notice any issues with your schedule, please contact the exams office immediately.

Best regards,
Examinations Office
"""
                # Send email
                if send_email(instructor['email'], subject, body):
                    stats['emails_sent'] += 1
                else:
                    stats['emails_failed'] += 1
                    stats['failed_details'].append({
                        "instructor_id": instructor_id,
                        "name": instructor_name,
                        "email": instructor['email'],
                        "error": "Email sending failed"
                    })
        
        db.close()
        return jsonify({
            "success": True,
            "message": "Email sending completed",
            "stats": stats,
            "sent_at": datetime.now().isoformat(),
            "source": "POST data" if 'timetable' in data else "cache"
        })
    
    except Exception as e:
        if db:
            db.close()
        return jsonify({
            "success": False, 
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500
        
if __name__ == "__main__":
    app.run(debug=True)

