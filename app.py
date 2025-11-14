from flask import Flask, render_template, request, redirect, url_for, session, flash, get_flashed_messages
import mysql.connector
from datetime import datetime, date
from functools import wraps

app = Flask(__name__)
app.secret_key = "secret_key_for_session"

# Hard-coded admin credentials (consider moving to env vars)
ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "1234"

# =========================
# MySQL Database Connection
# =========================
def get_db_connection():
    return mysql.connector.connect(
        host='localhost',
        user='root',
        password='1234',
        database='Hospital'
    )

# -------------------------
# Helper decorators / utils
# -------------------------
def ensure_patient_access():
    """Return (False, redirect_response) if current session is admin and is not allowed."""
    if session.get("is_admin"):
        flash("Admins cannot access patient pages.", "warning")
        return False, redirect(url_for("admin_dashboard"))
    return True, None


def admin_only(f):
    """Restrict access to admins only."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('is_admin'):
            flash("Admin access only.", "danger")
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


# Small helper to call MySQL functions that return a scalar
def call_mysql_function(conn, func_name, params):
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute(f"SELECT {func_name}(%s) AS result;", params)
        row = cur.fetchone()
        return row['result'] if row else None
    finally:
        cur.close()


# =========================
# Routes
# =========================
@app.route('/')
def home():
    if "patient_id" not in session or session.get('is_admin'):
        flash("Please log in as a patient to access your dashboard.", "danger")
        return redirect(url_for('login'))

    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    # ✅ Nested Query version:
    cur.execute("""
        SELECT 
            a.appointment_id,
            DATE(a.appointment_date) AS appointment_date,
            TIME(a.appointment_date) AS appointment_time,
            a.status,
            CONCAT(d.first_name, ' ', d.last_name) AS doctor_name
        FROM appointment AS a
        JOIN doctor AS d 
            ON a.doctor_id = d.doctor_id
        WHERE a.doctor_id IN (
            SELECT doctor_id 
            FROM appointment 
            WHERE patient_id = %s
              AND (status = 'Pending' OR status = 'Scheduled')
        )
        AND a.patient_id = %s
        ORDER BY a.appointment_date ASC;
    """, (session['patient_id'], session['patient_id']))

    appointments = cur.fetchall()

    cur.close()
    conn.close()

    return render_template("home.html", username=session["username"], appointments=appointments)



@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST' and request.form.get('username') == ADMIN_USERNAME:
        flash("That username is reserved.", "danger")
        return redirect(url_for('signup'))

    if request.method == 'POST':
        first_name = request.form['first_name']
        last_name = request.form['last_name']
        gender = request.form['gender']
        dob = request.form['dob']
        blood_group = request.form['blood_group']
        username = request.form['username']
        password = request.form['password']

        phone_numbers = request.form.getlist('phone_numbers[]')
        emails = request.form.getlist('emails[]')

        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)

        cur.execute("SELECT * FROM patient WHERE username = %s", (username,))
        existing_user = cur.fetchone()

        if existing_user:
            flash("Username already exists!", "danger")
        else:
            # Use stored procedure AddNewPatient (created in DB)
            # Stored proc signature:
            # AddNewPatient(p_first_name, p_last_name, p_gender, p_dob, p_registration_date, p_blood_group, p_username, p_password)
            # We'll use a regular cursor (no dict) for callproc
            cur.close()
            cur_proc = conn.cursor()
            try:
                registration_date = date.today()
                cur_proc.callproc('AddNewPatient', (
                    first_name,
                    last_name,
                    gender,
                    dob,
                    registration_date,
                    blood_group,
                    username,
                    password
                ))
                conn.commit()

                # Fetch the newly created patient to get patient_id
                cur_proc.close()
                cur = conn.cursor(dictionary=True)
                cur.execute("SELECT patient_id FROM patient WHERE username = %s", (username,))
                row = cur.fetchone()
                patient_id = row['patient_id'] if row else None

                # Insert phones/emails using the regular cursor
                if patient_id:
                    for phone in phone_numbers:
                        if phone.strip():
                            cur.execute("INSERT INTO patient_phone (patient_id, phone_number) VALUES (%s, %s)", (patient_id, phone.strip()))

                    for email in emails:
                        if email.strip():
                            cur.execute("INSERT INTO patient_email (patient_id, email_address) VALUES (%s, %s)", (patient_id, email.strip()))

                    conn.commit()
                    flash("Signup successful! Please log in.", "success")
                else:
                    flash("Signup succeeded but could not fetch new user id.", "warning")

            except Exception as e:
                conn.rollback()
                flash(f"Error during signup: {e}", "danger")
            finally:
                try:
                    cur_proc.close()
                except:
                    pass

        try:
            cur.close()
        except:
            pass
        conn.close()
        return redirect(url_for('login'))

    return render_template("signup.html")


@app.route('/login', methods=['GET', 'POST'])
def login():
    get_flashed_messages()

    if request.method == 'POST':
        username = request.form['username'].strip()  # ✅ Trim spaces
        password = request.form['password'].strip()  # (optional but safe)

        # Admin login check
        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            session.clear()
            session['username'] = ADMIN_USERNAME
            session['is_admin'] = True
            flash("Logged in as admin.", "info")
            return redirect(url_for('admin_dashboard'))

        # Patient login check
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT * FROM patient WHERE username = %s AND password = %s", (username, password))
        user = cur.fetchone()
        cur.close()
        conn.close()

        if user:
            session.clear()
            session['username'] = username
            session['patient_id'] = user['patient_id']
            session['is_admin'] = False
            flash("Login successful!", "success")
            return redirect(url_for('home'))
        else:
            flash("Invalid username or password", "danger")

    return render_template("login.html")


# -------------------------
# Admin Routes
# -------------------------
@app.route('/admin')
@admin_only
def admin_dashboard():
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    # Fetch only Pending and Scheduled appointments
    cur.execute("""
    SELECT 
        a.appointment_id,
        CONCAT(p.first_name, ' ', p.last_name) AS patient_name,
        CONCAT(d.first_name, ' ', d.last_name) AS doctor_name,
        DATE(a.appointment_date) AS appointment_date,
        TIME(a.appointment_date) AS appointment_time,
        a.status,
        n2.nurse_name AS assigned_nurse
    FROM appointment AS a
    JOIN doctor AS d ON a.doctor_id = d.doctor_id
    JOIN patient AS p ON a.patient_id = p.patient_id
    LEFT JOIN nurse_appointment AS na ON a.appointment_id = na.appointment_id
    LEFT JOIN nurse AS n2 ON na.nurse_id = n2.nurse_id
    WHERE DATE(a.appointment_date) >= CURDATE()
    ORDER BY a.appointment_date ASC;
""")

    appointments = cur.fetchall()

    # Fetch all nurses for dropdowns
    cur.execute("SELECT nurse_id, nurse_name FROM nurse ORDER BY nurse_name ASC;")
    nurses = cur.fetchall()

    # Example usage of GetDoctorAppointments function to display counts (optional)
    # We'll fetch a small mapping of doctor_id -> appointment_count
    cur.execute("SELECT doctor_id, CONCAT(first_name, ' ', last_name) AS name FROM doctor LIMIT 20;")
    doctors_sample = cur.fetchall()
    doctor_counts = []
    for d in doctors_sample:
        # Use the MySQL function GetDoctorAppointments
        count = call_mysql_function(conn, 'GetDoctorAppointments', (d['doctor_id'],))
        doctor_counts.append({'doctor_id': d['doctor_id'], 'name': d['name'], 'appointments': count})

    cur.close()
    conn.close()

    return render_template(
        "admin_dashboard.html",
        username=session.get("username"),
        appointments=appointments,
        nurses=nurses,
        doctor_counts=doctor_counts
    )


@app.route('/update_status/<int:appointment_id>', methods=['POST'])
@admin_only
def update_status(appointment_id):
    new_status = request.form.get('new_status')
    nurse_id = request.form.get('nurse_id')  # May be empty

    valid_statuses = ['Pending', 'Scheduled', 'Completed', 'Cancelled']
    if new_status not in valid_statuses:
        flash("Invalid status selected.", "danger")
        return redirect(url_for('admin_dashboard'))

    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    try:
        # Get current appointment info
        cur.execute("SELECT status FROM appointment WHERE appointment_id = %s", (appointment_id,))
        appointment = cur.fetchone()

        if not appointment:
            flash("Appointment not found.", "danger")
            return redirect(url_for('admin_dashboard'))

        current_status = appointment["status"]

        # ✅ Define allowed transitions
        allowed_transitions = {
            "Pending": ["Scheduled", "Cancelled"],
            "Scheduled": ["Completed", "Cancelled"],
            "Completed": [],
            "Cancelled": []
        }

        # ✅ Check if this transition is valid
        if new_status not in allowed_transitions.get(current_status, []):
            flash(f"Cannot change status from {current_status} to {new_status}.", "warning")
            return redirect(url_for('admin_dashboard'))

        # ✅ Update appointment status
        cur.execute("UPDATE appointment SET status = %s WHERE appointment_id = %s", (new_status, appointment_id))
        conn.commit()

        # ✅ If moving from Pending → Scheduled, optionally assign nurse
        if current_status == "Pending" and new_status == "Scheduled":
            if nurse_id and nurse_id.strip():
                cur.execute("SELECT * FROM nurse_appointment WHERE appointment_id = %s", (appointment_id,))
                exists = cur.fetchone()

                if not exists:
                    cur.execute("""
                        INSERT INTO nurse_appointment (nurse_id, appointment_id)
                        VALUES (%s, %s)
                    """, (nurse_id, appointment_id))
                    conn.commit()
                    flash(f"Nurse (ID: {nurse_id}) assigned to appointment #{appointment_id}.", "success")
                else:
                    flash("A nurse is already assigned to this appointment.", "warning")
            else:
                flash(f"Appointment #{appointment_id} scheduled without assigning a nurse.", "info")

        flash(f"Appointment #{appointment_id} marked as {new_status}.", "success")

    except Exception as e:
        conn.rollback()
        flash(f"Error updating status: {str(e)}", "danger")

    finally:
        cur.close()
        conn.close()

    return redirect(url_for('admin_dashboard'))


# Endpoint to promote a nurse using stored procedure PromoteNurse
@app.route('/promote_nurse', methods=['POST'])
@admin_only
def promote_nurse():
    nurse_id = request.form.get('nurse_id')
    increment = request.form.get('increment', type=float)

    if not nurse_id or increment is None:
        flash('Missing nurse id or increment value.', 'danger')
        return redirect(url_for('manage_departments'))

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.callproc('PromoteNurse', (nurse_id, increment))
        conn.commit()
        flash(f'Nurse {nurse_id} promoted successfully.', 'success')
    except Exception as e:
        conn.rollback()
        flash(f'Error promoting nurse: {e}', 'danger')
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('manage_departments'))


@app.route('/manage_departments')
@admin_only
def manage_departments():
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    # Fetch all departments
    cur.execute("""
        SELECT department_id, department_name, phone_number, location
        FROM department
        ORDER BY department_name;
    """)
    departments = cur.fetchall()

    dept_data = []

    for dept in departments:
        # Get doctors with salary
        cur.execute("""
            SELECT doctor_id AS id,
                   CONCAT(first_name, ' ', last_name) AS name,
                   specialty,
                   email_address AS email,
                   phone_number,
                   salary
            FROM doctor
            WHERE department_id = %s;
        """, (dept['department_id'],))
        doctors = cur.fetchall()

        # Get nurses with salary
        cur.execute("""
            SELECT nurse_id AS id,
                   nurse_name AS name,
                   email,
                   phone_number,
                   salary
            FROM nurse
            WHERE department_id = %s;
        """, (dept['department_id'],))
        nurses = cur.fetchall()

        # Get staff with salary
        cur.execute("""
            SELECT staff_id AS id,
                   CONCAT(first_name, ' ', last_name) AS name,
                   position,
                   email,
                   phone_number,
                   salary
            FROM staff
            WHERE department_id = %s;
        """, (dept['department_id'],))
        staff = cur.fetchall()

        dept_data.append({
            "id": dept["department_id"],
            "name": dept["department_name"],
            "location": dept["location"],
            "phone_number": dept["phone_number"],
            "doctors": doctors,
            "nurses": nurses,
            "staff": staff
        })

    cur.close()
    conn.close()

    return render_template("manage_departments.html", dept_data=dept_data, username=session.get("username"))


@app.route("/add_department", methods=["POST"])
@admin_only
def add_department():
    department_name = (request.form.get("department_name") or "").strip()
    location = (request.form.get("location") or "").strip()
    phone_number = (request.form.get("phone_number") or "").strip()

    # ✅ Basic validation
    if not department_name:
        flash("⚠️ Department name is required.", "warning")
        return redirect(url_for("manage_departments"))

    conn = get_db_connection()
    cur = conn.cursor()

    try:
        # ✅ Simple insert — MySQL handles department_id automatically
        query = """
            INSERT INTO department (department_name, phone_number, location)
            VALUES (%s, %s, %s)
        """
        cur.execute(query, (department_name, phone_number or None, location or None))
        conn.commit()

        # ✅ Debug info for safety
        print(f"Inserted department: {department_name}, ID = {cur.lastrowid}")
        flash(f"✅ Department '{department_name}' added successfully!", "success")

    except Exception as e:
        conn.rollback()
        print("❌ Error inserting department:", e)
        flash(f"❌ Error adding department: {str(e)}", "error")

    finally:
        cur.close()
        conn.close()

    return redirect(url_for("manage_departments"))

@app.route('/move_staff', methods=['POST'])
@admin_only
def move_staff():
    staff_type = request.form['staff_type']  # doctor, nurse, or staff
    staff_id = request.form['staff_id']
    new_department_id = request.form['new_department_id']

    conn = get_db_connection()
    cur = conn.cursor()

    if staff_type == 'doctor':
         # Call the stored procedure instead of running an UPDATE directly
         cur.callproc('AssignDoctorToDepartment', (staff_id, new_department_id))
    elif staff_type == 'nurse':
        cur.execute("UPDATE nurse SET department_id = %s WHERE nurse_id = %s", (new_department_id, staff_id))
    elif staff_type == 'staff':
        cur.execute("UPDATE staff SET department_id = %s WHERE staff_id = %s", (new_department_id, staff_id))

    conn.commit()
    cur.close()
    conn.close()

    flash(f"{staff_type.title()} moved successfully!", "success")
    return redirect(url_for('manage_departments'))


@app.route('/add_staff', methods=['POST'])
@admin_only
def add_staff():
    staff_type = request.form['staff_type']  # doctor, nurse, or staff
    first_name = request.form['first_name']
    last_name = request.form.get('last_name', '')
    department_id = request.form['department_id']
    specialty = request.form.get('specialty', None)
    email = request.form.get('email', None)
    phone = request.form.get('phone', None)
    position = request.form.get('position', None)

    conn = get_db_connection()
    cur = conn.cursor()

    if staff_type == 'doctor':
        cur.execute("""
            INSERT INTO doctor (first_name, last_name, specialty, email_address, phone_number, department_id)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (first_name, last_name, specialty, email, phone, department_id))
    elif staff_type == 'nurse':
        full_name = f"{first_name} {last_name}".strip()
        cur.execute("""
            INSERT INTO nurse (nurse_name, email, phone_number, department_id)
            VALUES (%s, %s, %s, %s)
        """, (full_name, email, phone, department_id))
    elif staff_type == 'staff':
        cur.execute("""
            INSERT INTO staff (first_name, last_name, email, phone_number, position, department_id)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (first_name, last_name, email, phone, position, department_id))

    conn.commit()
    cur.close()
    conn.close()

    flash(f"New {staff_type.title()} added successfully!", "success")
    return redirect(url_for('manage_departments'))

@app.route('/remove_staff', methods=['POST'])
@admin_only
def remove_staff():
    staff_type = request.form['staff_type']
    staff_id = request.form['staff_id']

    conn = get_db_connection()
    cur = conn.cursor()

    try:
        if staff_type == 'doctor':
            cur.execute("DELETE FROM doctor WHERE doctor_id = %s", (staff_id,))
        elif staff_type == 'nurse':
            cur.execute("DELETE FROM nurse WHERE nurse_id = %s", (staff_id,))
        elif staff_type == 'staff':
            cur.execute("DELETE FROM staff WHERE staff_id = %s", (staff_id,))

        conn.commit()
        flash(f"{staff_type.title()} removed successfully!", "success")

    except Exception as e:
        conn.rollback()
        flash(f"Error removing {staff_type}: {str(e)}", "danger")

    finally:
        cur.close()
        conn.close()

    return redirect(url_for('manage_departments'))

@app.route('/manage_bills')
@admin_only
def manage_bills():
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    # Fetch all bills and their patient info
    cur.execute("""
        SELECT 
            b.bill_id,
            CONCAT(p.first_name, ' ', p.last_name) AS patient_name,
            b.total_amount,
            b.payment_method,
            b.bill_date,
            b.status
        FROM bill AS b
        JOIN patient AS p ON b.patient_id = p.patient_id
        ORDER BY b.bill_date ASC
    """)
    bills = cur.fetchall()

    cur.close()
    conn.close()

    return render_template("manage_bills.html", bills=bills, username=session.get("username"))


@app.route('/update_bill', methods=['POST'])
@admin_only
def update_bill():
    bill_id = request.form.get('bill_id')
    total_amount = request.form.get('total_amount')
    payment_method = request.form.get('payment_method')
    new_status = request.form.get('new_status')

    conn = get_db_connection()
    cur = conn.cursor()

    try:
        cur.execute("""
            UPDATE bill
            SET total_amount = %s, payment_method = %s, status = %s
            WHERE bill_id = %s
        """, (total_amount, payment_method, new_status, bill_id))
        conn.commit()
        flash(f"Bill ID {bill_id} updated successfully!", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error updating bill: {str(e)}", "danger")
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('manage_bills'))


@app.route('/manage_rooms')
@admin_only
def manage_rooms():
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    cur.execute("""
        SELECT r.room_id,
               r.department_id,
               d.department_name,
               r.room_number,
               r.bed_count,
               r.room_type,
               r.room_status
        FROM room r
        LEFT JOIN department d ON r.department_id = d.department_id
        ORDER BY d.department_name, r.room_number;
    """)
    rooms = cur.fetchall()

    cur.execute("SELECT department_id, department_name FROM department ORDER BY department_name;")
    departments = cur.fetchall()

    cur.close()
    conn.close()
    return render_template("manage_rooms.html", rooms=rooms, departments=departments, username=session.get("username"))


@app.route('/update_room', methods=['POST'])
@admin_only
def update_room():
    room_id = request.form.get('room_id')
    room_number = request.form.get('room_number')
    bed_count = request.form.get('bed_count') or None
    room_type = request.form.get('room_type') or None
    room_status = request.form.get('room_status') or 'Available'
    department_id = request.form.get('department_id') or None

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            UPDATE room
            SET room_number = %s,
                bed_count = %s,
                room_type = %s,
                room_status = %s,
                department_id = %s
            WHERE room_id = %s
        """, (room_number, bed_count, room_type, room_status, department_id, room_id))
        conn.commit()
        flash(f"Room {room_number} updated successfully.", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error updating room: {e}", "danger")
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('manage_rooms'))


@app.route('/add_room', methods=['POST'])
@admin_only
def add_room():
    room_number = request.form.get('room_number')
    bed_count = request.form.get('bed_count') or None
    room_type = request.form.get('room_type') or None
    room_status = request.form.get('room_status') or 'Available'
    department_id = request.form.get('department_id') or None

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            INSERT INTO room (department_id, room_number, bed_count, room_type, room_status)
            VALUES (%s, %s, %s, %s, %s)
        """, (department_id, room_number, bed_count, room_type, room_status))
        conn.commit()
        flash(f"Room {room_number} added successfully.", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error adding room: {e}", "danger")
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('manage_rooms'))


@app.route('/remove_room', methods=['POST'])
@admin_only
def remove_room():
    room_id = request.form.get('room_id')

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM room WHERE room_id = %s", (room_id,))
        conn.commit()
        flash("Room removed successfully.", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error removing room: {e}", "danger")
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('manage_rooms'))


@app.route('/manage_patients')
@admin_only
def manage_patients():
    """Show all patients with option to view or remove."""
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    cur.execute("""
        SELECT patient_id, first_name, last_name, gender, dob, blood_group, registration_date, username
        FROM patient
        ORDER BY registration_date ASC;
    """)
    patients = cur.fetchall()

    cur.close()
    conn.close()

    return render_template("manage_patients.html", patients=patients, username=session.get("username"))


@app.route('/view_patient/<int:patient_id>')
@admin_only
def view_patient(patient_id):
    """Show detailed info about a single patient."""
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    # Patient personal info
    cur.execute("SELECT * FROM patient WHERE patient_id = %s", (patient_id,))
    patient = cur.fetchone()

    if not patient:
        flash("Patient not found.", "danger")
        return redirect(url_for('manage_patients'))

    # Emergency contacts
    cur.execute("""
        SELECT contact_name, relationship, phone_number
        FROM emergency_contact
        WHERE patient_id = %s
    """, (patient_id,))
    emergency_contacts = cur.fetchall()

    # Medical records (auto-generated by trigger)
    cur.execute("""
        SELECT mr.record_id,
               mr.diagnosis,
               mr.treatment,
               mr.record_date,
               CONCAT(d.first_name, ' ', d.last_name) AS doctor_name
        FROM medical_record AS mr
        LEFT JOIN doctor AS d ON mr.doctor_id = d.doctor_id
        WHERE mr.patient_id = %s
        ORDER BY mr.record_date DESC
    """, (patient_id,))
    medical_records = cur.fetchall()

    # Completed or cancelled appointments
    cur.execute("""
        SELECT 
            a.appointment_id,
            DATE(a.appointment_date) AS appointment_date,
            TIME(a.appointment_date) AS appointment_time,
            a.status,
            CONCAT(d.first_name, ' ', d.last_name) AS doctor_name
        FROM appointment AS a
        JOIN doctor AS d ON a.doctor_id = d.doctor_id
        WHERE a.patient_id = %s AND a.status IN ('Completed', 'Cancelled')
        ORDER BY a.appointment_date DESC
    """, (patient_id,))
    appointments = cur.fetchall()

    # Bills
    cur.execute("""
        SELECT bill_id, total_amount, payment_method, bill_date, status
        FROM bill
        WHERE patient_id = %s
        ORDER BY bill_date DESC
    """, (patient_id,))
    bills = cur.fetchall()

    # ✅ Aggregate Query: Calculate total pending bill amount
    cur.execute("""
        SELECT COALESCE(SUM(total_amount), 0) AS total_pending
        FROM bill
        WHERE patient_id = %s AND status = 'Pending';
    """, (patient_id,))
    total_pending_result = cur.fetchone()
    total_pending = total_pending_result['total_pending'] if total_pending_result else 0

    # ✅ Use MySQL function CalculateTotalBill to get total bill (all bills)
    total_bill = call_mysql_function(conn, 'CalculateTotalBill', (patient_id,))

    cur.close()
    conn.close()

    return render_template("view_patient.html",
                           patient=patient,
                           emergency_contacts=emergency_contacts,
                           medical_records=medical_records,
                           appointments=appointments,
                           bills=bills,
                           total_pending=total_pending,
                           total_bill=total_bill,
                           username=session.get("username"))


@app.route('/update_medical_record', methods=['POST'])
@admin_only
def update_medical_record():
    """Allows admin to edit an existing medical record if needed."""
    record_id = request.form.get('record_id')
    diagnosis = request.form.get('diagnosis')
    treatment = request.form.get('treatment')

    conn = get_db_connection()
    cur = conn.cursor()

    try:
        cur.execute("""
            UPDATE medical_record
            SET diagnosis = %s, treatment = %s
            WHERE record_id = %s
        """, (diagnosis, treatment, record_id))
        conn.commit()
        flash("Medical record updated successfully.", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error updating record: {e}", "danger")
    finally:
        cur.close()
        conn.close()

    return redirect(request.referrer)


@app.route('/remove_patient', methods=['POST'])
@admin_only
def remove_patient():
    """Removes a patient and all related data."""
    patient_id = request.form.get('patient_id')

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        # Delete all related data in correct order
        cur.execute("DELETE FROM emergency_contact WHERE patient_id = %s", (patient_id,))
        cur.execute("DELETE FROM medical_record WHERE patient_id = %s", (patient_id,))
        cur.execute("DELETE FROM appointment WHERE patient_id = %s", (patient_id,))
        cur.execute("DELETE FROM bill WHERE patient_id = %s", (patient_id,))
        cur.execute("DELETE FROM patient WHERE patient_id = %s", (patient_id,))
        conn.commit()
        flash("Patient and related data removed successfully.", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error removing patient: {e}", "danger")
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('manage_patients'))

# -------------------------
# Patient routes
# -------------------------


@app.route("/create_appointment", methods=['GET', 'POST'])
def create_appointment():
    if "patient_id" not in session or session.get('is_admin'):
        flash("Please log in as a patient to book an appointment.", "danger")
        return redirect(url_for('login') if not session.get('is_admin') else url_for('admin_dashboard'))

    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    cur.execute("SELECT doctor_id, CONCAT(first_name, ' ', last_name) AS doctor_name FROM doctor")
    doctors = cur.fetchall()

    if request.method == 'POST':
        doctor_id = request.form['doctor_id']
        appointment_date = request.form['appointment_date']
        appointment_time = request.form['appointment_time']

        appointment_datetime = datetime.strptime(f"{appointment_date} {appointment_time}", "%Y-%m-%d %H:%M")

        cur.execute("""
            INSERT INTO appointment (patient_id, doctor_id, appointment_date, status)
            VALUES (%s, %s, %s, %s)
        """, (session['patient_id'], doctor_id, appointment_datetime, 'Pending'))

        conn.commit()
        flash("Appointment created successfully!", "success")
        cur.close()
        conn.close()
        return redirect(url_for('home'))

    cur.close()
    conn.close()
    return render_template("create_appointment.html", username = session['username'], doctors=doctors)


@app.route("/view_appointments")
def view_appointments():
    if "patient_id" not in session or session.get('is_admin'):
        flash("Please log in as a patient to view your appointments.", "danger")
        return redirect(url_for('login') if not session.get('is_admin') else url_for('admin_dashboard'))

    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    # ✅ Fetch only Cancelled and Completed appointments
    cur.execute("""
        SELECT 
            a.appointment_id,
            DATE(a.appointment_date) AS appointment_date,
            TIME(a.appointment_date) AS appointment_time,
            a.status,
            CONCAT(d.first_name, ' ', d.last_name) AS doctor_name
        FROM appointment AS a
        JOIN doctor AS d ON a.doctor_id = d.doctor_id
        WHERE a.patient_id = %s AND a.status IN ('Cancelled', 'Completed')
        ORDER BY a.appointment_date DESC
    """, (session['patient_id'],))

    appointments = cur.fetchall()
    cur.close()
    conn.close()

    return render_template("view_appointments.html", username=session["username"], appointments=appointments)


@app.route("/view_bills")
def view_bills():
    if "patient_id" not in session or session.get('is_admin'):
        flash("Please log in as a patient to view your bills.", "danger")
        return redirect(url_for('login') if not session.get('is_admin') else url_for('admin_dashboard'))

    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    # ✅ Fetch only finalized bills (with payment method set)
    cur.execute("""
        SELECT 
            b.bill_id,
            b.total_amount,
            b.payment_method,
            b.bill_date,
            b.status
        FROM bill AS b
        WHERE b.patient_id = %s
          AND b.payment_method IS NOT NULL
          AND b.total_amount > 0
        ORDER BY b.bill_date DESC
    """, (session['patient_id'],))

    bills = cur.fetchall()

    cur.close()
    conn.close()

    return render_template("view_bills.html", username=session["username"], bills=bills)


@app.route("/view_profile", methods=['GET', 'POST'])
def view_profile():
    if "patient_id" not in session or session.get('is_admin'):
        flash("Please log in as a patient to view your profile.", "danger")
        return redirect(url_for('login') if not session.get('is_admin') else url_for('admin_dashboard'))

    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    patient_id = session['patient_id']

    # =============================
    # Handle Add/Edit operations
    # =============================
    if request.method == 'POST':
        action = request.form.get('action')

        # Add new phone
        if action == 'add_phone':
            phone_number = request.form.get('phone_number')
            if phone_number:
                cur.execute("""
                    INSERT INTO patient_phone (patient_id, phone_number)
                    VALUES (%s, %s)
                    ON DUPLICATE KEY UPDATE phone_number = VALUES(phone_number)
                """, (patient_id, phone_number))
                conn.commit()
                flash("Phone number added successfully.", "success")

        # Add new email
        elif action == 'add_email':
            email_address = request.form.get('email_address')
            if email_address:
                cur.execute("""
                    INSERT INTO patient_email (patient_id, email_address)
                    VALUES (%s, %s)
                    ON DUPLICATE KEY UPDATE email_address = VALUES(email_address)
                """, (patient_id, email_address))
                conn.commit()
                flash("Email address added successfully.", "success")

        # Add new emergency contact
        elif action == 'add_emergency':
            contact_name = request.form.get('contact_name')
            relationship = request.form.get('relationship')
            phone_number = request.form.get('contact_phone')
            if contact_name and phone_number:
                cur.execute("""
                    INSERT INTO emergency_contact (patient_id, contact_name, relationship, phone_number)
                    VALUES (%s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE relationship = VALUES(relationship), phone_number = VALUES(phone_number)
                """, (patient_id, contact_name, relationship, phone_number))
                conn.commit()
                flash("Emergency contact added successfully.", "success")

        # Delete a phone/email/emergency contact
        elif action == 'delete':
            record_type = request.form.get('type')
            value = request.form.get('value')
            if record_type == 'phone':
                cur.execute("DELETE FROM patient_phone WHERE patient_id = %s AND phone_number = %s", (patient_id, value))
            elif record_type == 'email':
                cur.execute("DELETE FROM patient_email WHERE patient_id = %s AND email_address = %s", (patient_id, value))
            elif record_type == 'emergency':
                cur.execute("DELETE FROM emergency_contact WHERE patient_id = %s AND contact_name = %s", (patient_id, value))
            conn.commit()
            flash(f"{record_type.capitalize()} deleted successfully.", "info")

        return redirect(url_for('view_profile'))

    # =============================
    # Fetch profile details
    # =============================
    cur.execute("SELECT * FROM patient WHERE patient_id = %s", (patient_id,))
    profile = cur.fetchone()

    cur.execute("SELECT phone_number FROM patient_phone WHERE patient_id = %s", (patient_id,))
    phones = [row['phone_number'] for row in cur.fetchall()]

    cur.execute("SELECT email_address FROM patient_email WHERE patient_id = %s", (patient_id,))
    emails = [row['email_address'] for row in cur.fetchall()]

    cur.execute("""
        SELECT contact_name, relationship, phone_number
        FROM emergency_contact
        WHERE patient_id = %s
    """, (patient_id,))
    emergency_contacts = cur.fetchall()

    cur.close()
    conn.close()

    return render_template(
        "view_profile.html",
        profile=profile,
        phones=phones,
        emails=emails,
        emergency_contacts=emergency_contacts,
        username=session["username"]
    )


@app.route("/view_medical_records")
def view_medical_records():
    if "patient_id" not in session or session.get('is_admin'):
        flash("Please log in as a patient to view your medical records.", "danger")
        return redirect(url_for('login') if not session.get('is_admin') else url_for('admin_dashboard'))

    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    # ✅ Updated query according to the actual table schema
    cur.execute("""
        SELECT 
            m.record_id,
            m.diagnosis,
            m.treatment,
            m.record_date,
            CONCAT(d.first_name, ' ', d.last_name) AS doctor_name
        FROM medical_record AS m
        LEFT JOIN doctor AS d ON m.doctor_id = d.doctor_id
        WHERE m.patient_id = %s
        ORDER BY m.record_date DESC
    """, (session['patient_id'],))

    records = cur.fetchall()
    cur.close()
    conn.close()

    return render_template("view_medical_records.html", username=session["username"], records=records)



@app.route('/logout')
def logout():
    get_flashed_messages()
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for('login'))


if __name__ == "__main__":
    app.run(debug=True, port=5000)
