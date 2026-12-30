import csv
import io
import os
import re
from datetime import timedelta
from decimal import Decimal

import requests
import urllib3
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from requests.auth import HTTPBasicAuth

from .models import (
    Appointment,
    DailySale,
    DoctorConsultation,
    MedicineInventory,
    Patient,
    SaleItem,
    VisitQueue,
)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def normalize_phone(raw_phone):
    """Badilisha namba za TZ (07..., 06..., +255...) kuwa 255XXXXXXXXX; rudisha '' kama si halali."""
    digits = re.sub(r'\D', '', str(raw_phone or ''))
    if not digits:
        return ''
    if digits.startswith('255') and len(digits) == 12:
        normalized = digits
    elif digits.startswith('0') and len(digits) == 10:
        normalized = '255' + digits[1:]
    elif digits.startswith(('6', '7')) and len(digits) == 9:
        normalized = '255' + digits
    else:
        return ''

    if normalized.startswith(('2556', '2557')) and len(normalized) == 12:
        return normalized
    return ''


def extract_contact_from_row(row):
    """Soma jina na simu kutoka CSV ya Google Contacts au CSV ya kawaida."""
    normalized_row = {
        (k or '').strip().lower(): (v or '').strip()
        for k, v in row.items()
        if k is not None
    }

    name_keys = [
        'name',
        'full_name',
        'full name',
        'display name',
        'contact name',
        'client name',
        'patient name',
        'contact',
    ]
    name = ''
    for key in name_keys:
        if normalized_row.get(key):
            name = normalized_row[key]
            break

    if not name:
        parts = [
            normalized_row.get('first name', ''),
            normalized_row.get('given name', ''),
            normalized_row.get('middle name', ''),
            normalized_row.get('additional name', ''),
            normalized_row.get('last name', ''),
            normalized_row.get('family name', ''),
        ]
        seen_parts = []
        for part in parts:
            if part and part.lower() not in {p.lower() for p in seen_parts}:
                seen_parts.append(part)
        name = ' '.join(seen_parts).strip()

    if not name:
        values = list(normalized_row.values())
        if values and not re.fullmatch(r'[\+\d\s\-()]+', values[0]):
            name = values[0]

    phone_keys = [
        'phone 1 - value',
        'phone',
        'mobile',
        'mobile phone',
        'phone 2 - value',
        'phone 3 - value',
        'whatsapp',
    ]
    phone = ''
    for key in phone_keys:
        candidate = normalize_phone(normalized_row.get(key, ''))
        if candidate:
            phone = candidate
            break

    if not phone:
        for key, val in normalized_row.items():
            if any(token in key for token in ('phone', 'mobile', 'tel', 'simu')) and val:
                candidate = normalize_phone(val)
                if candidate:
                    phone = candidate
                    break

    return name, phone


# --- NEXTSMS API ---
def send_nextsms(phone, message):
    try:
        clean_phone = normalize_phone(phone)
        if not clean_phone:
            return False, "Namba ya simu si sahihi."

        sender_id = os.getenv('NEXTSMS_SENDER_ID', 'UZAZI CARE')
        sms_user = os.getenv('NEXTSMS_USERNAME', 'paulismail990.c0f')
        sms_pass = os.getenv('NEXTSMS_PASSWORD', 'eagle345')

        url = "https://messaging-service.co.tz/api/sms/v1/text/single"
        payload = {"from": sender_id, "to": clean_phone, "text": message}
        headers = {"Content-Type": "application/json", "Accept": "application/json"}

        res = requests.post(
            url,
            json=payload,
            headers=headers,
            auth=HTTPBasicAuth(sms_user, sms_pass),
            verify=True,
            timeout=15,
        )
        ok = 200 <= res.status_code < 300
        if not ok:
            print(f"SMS Failed ({res.status_code}): {res.text}")
        return ok, f"HTTP {res.status_code}: {res.text[:140]}"
    except Exception as e:
        print(f"SMS Error: {e}")
        return False, str(e)


# --- ULINZI NA LOG-IN (RBAC) ---
def login_view(request):
    if request.user.is_authenticated:
        if not request.user.is_superuser:
            return redirect('doctor_dashboard')
        return redirect('reception_dashboard')

    if request.method == 'POST':
        user = authenticate(
            request,
            username=request.POST.get('username'),
            password=request.POST.get('password'),
        )
        if user:
            login(request, user)
            if not user.is_superuser:
                return redirect('doctor_dashboard')
            return redirect('reception_dashboard')
        messages.error(request, "Jina au Nenosiri sio sahihi.")
    return render(request, 'clinic/login.html')


def logout_view(request):
    logout(request)
    return redirect('login')


# --- MAPOKEZI (RECEPTION) ---
@login_required(login_url='login')
def reception_dashboard(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')

    today = timezone.localdate()
    week_start = today - timedelta(days=6)
    booking_unit = Decimal('10000.00')

    today_sales = (
        DailySale.objects.filter(created_at__date=today)
        .aggregate(total=Sum('amount_paid'))['total']
        or Decimal('0.00')
    )
    today_bookings = (
        Appointment.objects.filter(appointment_date=today).count() * booking_unit
    )

    weekly_sales = (
        DailySale.objects.filter(created_at__date__gte=week_start, created_at__date__lte=today)
        .aggregate(total=Sum('amount_paid'))['total']
        or Decimal('0.00')
    )
    weekly_bookings = (
        Appointment.objects.filter(appointment_date__gte=week_start, appointment_date__lte=today).count()
        * booking_unit
    )

    pending_payments_count = VisitQueue.objects.filter(status='Pharmacy').count()

    context = {
        'total_patients': Patient.objects.count(),
        'todays_visits': VisitQueue.objects.filter(created_at__date=today).count(),
        'today_revenue': today_sales + today_bookings,
        'weekly_revenue': weekly_sales + weekly_bookings,
        'pending_payments': pending_payments_count,
        'waiting_patients': (
            VisitQueue.objects.select_related('patient')
            .filter(status='Waiting')
            .order_by('created_at')
        ),
        'today_appointments': (
            Appointment.objects.select_related('patient')
            .filter(appointment_date=today)
            .order_by('appointment_time')
        ),
    }
    return render(request, 'clinic/reception_dashboard.html', context)


@login_required(login_url='login')
def patients_list(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    query = (request.GET.get('q') or '').strip()
    patients = Patient.objects.all().order_by('-created_at')
    if query:
        patients = patients.filter(
            Q(name__icontains=query)
            | Q(phone__icontains=query)
            | Q(patient_id_code__icontains=query)
        )
    return render(request, 'clinic/patients.html', {'patients': patients, 'query': query})


@login_required(login_url='login')
def register_patient(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()
        phone = normalize_phone(request.POST.get('phone'))

        if not name or not phone:
            messages.error(request, "Tafadhali weka jina kamili na namba sahihi ya simu (mfano 07... au 255...).")
            return redirect('patients_list')

        patient, created = Patient.objects.get_or_create(
            phone=phone,
            defaults={'name': name},
        )
        if created:
            msg = (
                f"Hello {name}, Karibu UZAZI CARE CENTER. Kituo bora kwa huduma za afya ya uzazi, "
                f"magonjwa ya kina mama, na vipimo. ID yako ni {patient.patient_id_code}. "
                f"WhatsApp: +255 750825834. Piga: 0697351104."
            )
            ok, detail = send_nextsms(phone, msg)
            if ok:
                messages.success(request, f"{name} amesajiliwa na SMS ya Ukaribisho imetumwa!")
            else:
                messages.warning(request, f"{name} amesajiliwa, lakini SMS haijatumwa ({detail}).")
        else:
            messages.info(request, f"Mgonjwa mwenye namba {phone} tayari yupo ({patient.name}).")
    return redirect('patients_list')


@login_required(login_url='login')
def upload_patients_csv(request):
    """Manual CSV upload: huchuja contacts mpya pekee na kuruka duplicates zote."""
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    if request.method != 'POST':
        return redirect('patients_list')

    csv_file = request.FILES.get('csv_file')
    send_welcome_sms = request.POST.get('send_welcome_sms') == 'on'

    if not csv_file or not csv_file.name.lower().endswith('.csv'):
        messages.error(request, "Tafadhali chagua faili sahihi la .csv.")
        return redirect('patients_list')

    try:
        decoded = csv_file.read().decode('utf-8-sig', errors='replace')
    except Exception:
        messages.error(request, "Imeshindikana kusoma faili la CSV. Hakikisha ni UTF-8 CSV.")
        return redirect('patients_list')

    sample = decoded[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=',;\t')
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(io.StringIO(decoded), dialect=dialect)
    if not reader.fieldnames:
        messages.error(request, "Faili la CSV halina vichwa vya safu (headers).")
        return redirect('patients_list')

    existing_phones = {
        norm for p in Patient.objects.values_list('phone', flat=True)
        if (norm := normalize_phone(p))
    }
    seen_in_upload = set()

    new_patients = []
    skipped_duplicates = 0
    skipped_invalid = 0

    for row in reader:
        name, phone = extract_contact_from_row(row)
        if not phone:
            skipped_invalid += 1
            continue

        if phone in existing_phones or phone in seen_in_upload:
            skipped_duplicates += 1
            continue

        seen_in_upload.add(phone)
        new_patients.append(Patient(name=name or 'Mteja (CSV)', phone=phone))

    if not new_patients:
        messages.info(
            request,
            f"Hakuna contact mpya iliyoingia. Marudio yaliyorukwa: {skipped_duplicates}, Namba batili/tupu: {skipped_invalid}.",
        )
        return redirect('patients_list')

    with transaction.atomic():
        for patient in new_patients:
            patient.save()

    if send_welcome_sms:
        for p in new_patients:
            msg = (
                f"Hello {p.name}, Karibu UZAZI CARE CENTER. ID yako ni {p.patient_id_code}. "
                f"WhatsApp: +255 750825834. Piga: 0697351104."
            )
            send_nextsms(p.phone, msg)

    messages.success(
        request,
        f"Imekamilika: Wapya {len(new_patients)}, Marudio yaliyorukwa {skipped_duplicates}, Batili/tupu {skipped_invalid}.",
    )
    return redirect('patients_list')


@login_required(login_url='login')
def delete_patient(request, patient_id):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    patient = get_object_or_404(Patient, id=patient_id)
    name = patient.name
    patient.delete()
    messages.success(request, f"Mteja {name} amefutwa kwenye mfumo.")
    return redirect('patients_list')


@login_required(login_url='login')
def checkin_patient(request, patient_id):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    patient = get_object_or_404(Patient, id=patient_id)
    VisitQueue.objects.create(patient=patient, status='Waiting', balance_paid=Decimal('80000.00'))
    messages.success(request, f"{patient.name} amepelekwa kwa Daktari.")
    return redirect('reception_dashboard')


# --- MIADI (APPOINTMENTS - MASTER SCHEDULING) ---
@login_required(login_url='login')
def appointments_list(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')

    query = (request.GET.get('q') or '').strip()
    filter_type = (request.GET.get('filter') or 'all').strip().lower()
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    week_end = today + timedelta(days=6)

    base_qs = Appointment.objects.select_related('patient')

    counts = {
        'today': base_qs.filter(appointment_date=today).count(),
        'tomorrow': base_qs.filter(appointment_date=tomorrow).count(),
        'week': base_qs.filter(appointment_date__gte=today, appointment_date__lte=week_end).count(),
        'upcoming': base_qs.filter(appointment_date__gt=today).count(),
        'past': base_qs.filter(appointment_date__lt=today).count(),
        'all': base_qs.count(),
    }

    appointments = base_qs.order_by('appointment_date', 'appointment_time')

    if filter_type == 'today':
        appointments = appointments.filter(appointment_date=today)
        section_title = 'Today'
    elif filter_type == 'tomorrow':
        appointments = appointments.filter(appointment_date=tomorrow)
        section_title = 'Tomorrow'
    elif filter_type == 'week':
        appointments = appointments.filter(appointment_date__gte=today, appointment_date__lte=week_end)
        section_title = 'This Week'
    elif filter_type == 'upcoming':
        appointments = appointments.filter(appointment_date__gt=today)
        section_title = 'Upcoming'
    elif filter_type == 'past':
        appointments = appointments.filter(appointment_date__lt=today).order_by('-appointment_date', '-appointment_time')
        section_title = 'Past'
    else:
        filter_type = 'all'
        section_title = 'All Appointments'

    if query:
        appointments = appointments.filter(
            Q(patient__name__icontains=query)
            | Q(patient__phone__icontains=query)
            | Q(patient__patient_id_code__icontains=query)
        )

    return render(
        request,
        'clinic/appointments.html',
        {
            'patients': Patient.objects.order_by('name'),
            'appointments': appointments,
            'counts': counts,
            'section_title': section_title,
            'query': query,
            'filter_type': filter_type,
            'today': today,
        },
    )


@login_required(login_url='login')
def send_appointments_sms(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    if request.method != 'POST':
        return redirect('appointments_list')

    filter_type = (request.POST.get('filter') or 'today').strip().lower()
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    week_end = today + timedelta(days=6)

    qs = Appointment.objects.select_related('patient')
    if filter_type == 'today':
        qs = qs.filter(appointment_date=today)
    elif filter_type == 'tomorrow':
        qs = qs.filter(appointment_date=tomorrow)
    elif filter_type == 'week':
        qs = qs.filter(appointment_date__gte=today, appointment_date__lte=week_end)
    elif filter_type == 'upcoming':
        qs = qs.filter(appointment_date__gt=today)

    sent = 0
    failed = 0
    for app in qs:
        time_str = app.appointment_time.strftime('%H:%M') if app.appointment_time else ''
        msg = (
            f"Habari {app.patient.name}, ukumbusho wa miadi yako UZAZI CARE CENTER "
            f"tarehe {app.appointment_date} {time_str}. Karibu."
        )
        ok, _ = send_nextsms(app.patient.phone, msg)
        if ok:
            sent += 1
        else:
            failed += 1

    messages.success(request, f"SMS za miadi zimetumwa: {sent}, zilizofeli: {failed}.")
    return redirect(f"/appointments/?filter={filter_type}")


@login_required(login_url='login')
def book_appointment(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    if request.method == 'POST':
        patient = get_object_or_404(Patient, id=request.POST.get('patient_id'))
        date = request.POST.get('date')
        time_val = request.POST.get('time') or None
        status_val = (request.POST.get('status') or 'Confirmed').strip()

        Appointment.objects.create(
            patient=patient,
            appointment_date=date,
            appointment_time=time_val,
            booking_fee=Decimal('19000.00'),
            status=status_val,
        )

        time_label = f" Saa {time_val}" if time_val else ""
        msg = (
            f"Hello {patient.name}, Karibu UZAZI CARE CENTER.\n"
            f"Appointment Yako Ni: {date}{time_label}\n"
            f"ID yako ni {patient.patient_id_code}.\n"
            f"Tafadhali fika On Time.\n"
            f"Kwa maswali WhatsApp +255 750825834 au Piga 0697351104."
        )
        ok, detail = send_nextsms(patient.phone, msg)
        if ok:
            messages.success(request, "Miadi imehifadhiwa na SMS ya Booking imetumwa!")
        else:
            messages.warning(request, f"Miadi imehifadhiwa, lakini SMS haijatumwa ({detail}).")
    return redirect('appointments_list')


@login_required(login_url='login')
def reschedule_appointment(request, app_id):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    if request.method == 'POST':
        app = get_object_or_404(Appointment, id=app_id)
        new_date = request.POST.get('new_date') or app.appointment_date
        new_time = request.POST.get('new_time') or app.appointment_time

        app.appointment_date = new_date
        app.appointment_time = new_time
        app.save()

        time_label = f" Saa {new_time}" if new_time else ""
        msg = (
            f"Hello {app.patient.name}, Karibu UZAZI CARE CENTER.\n"
            f"Appointment Yako Imebadilishwa Kuwa: {new_date}{time_label}\n"
            f"ID yako ni {app.patient.patient_id_code}.\n"
            f"Tafadhali fika On Time.\n"
            f"WhatsApp +255 750825834."
        )
        ok, detail = send_nextsms(app.patient.phone, msg)
        if ok:
            messages.success(request, "Miadi imebadilishwa na SMS mpya imetumwa!")
        else:
            messages.warning(request, f"Miadi imebadilishwa, lakini SMS haijatumwa ({detail}).")
    return redirect('appointments_list')


# --- FOLLOW UP ---
@login_required(login_url='login')
def follow_up_dashboard(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    patients = Patient.objects.all().order_by('-created_at')
    return render(request, 'clinic/follow_up.html', {'patients': patients})


@login_required(login_url='login')
def send_follow_up(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    if request.method == 'POST':
        msg = (request.POST.get('message') or '').strip()
        target = request.POST.get('target')

        if not msg:
            messages.error(request, "Tafadhali andika ujumbe wa SMS.")
            return redirect('follow_up_dashboard')

        if target == 'all':
            patients = Patient.objects.all()
            sent = 0
            failed = 0
            for p in patients:
                ok, _ = send_nextsms(p.phone, msg)
                if ok:
                    sent += 1
                else:
                    failed += 1
            messages.success(request, f"Broadcast: Zilizotuma {sent}, Zilizofeli {failed}.")
        elif target == 'selected':
            patient_ids = request.POST.getlist('patient_ids')
            patients = Patient.objects.filter(id__in=patient_ids)
            if not patients.exists():
                messages.warning(request, "Hakuna mgonjwa aliye-highlight / kuchaguliwa.")
                return redirect('follow_up_dashboard')
            sent = 0
            failed = 0
            for p in patients:
                ok, _ = send_nextsms(p.phone, msg)
                if ok:
                    sent += 1
                else:
                    failed += 1
            messages.success(request, f"Walio-highlight: Zilizotuma {sent}, Zilizofeli {failed}.")
        else:
            p = get_object_or_404(Patient, id=request.POST.get('patient_id'))
            ok, detail = send_nextsms(p.phone, msg)
            if ok:
                messages.success(request, f"Ujumbe umetumwa kwa {p.name}.")
            else:
                messages.warning(request, f"SMS kwa {p.name} haijatumwa ({detail}).")
    return redirect('follow_up_dashboard')


# --- DAKTARI (DOCTOR'S DESK) ---
@login_required(login_url='login')
def doctor_dashboard(request):
    query = request.GET.get('q')
    queue = VisitQueue.objects.select_related('patient').filter(status='Waiting').order_by('created_at')
    if query:
        queue = queue.filter(
            Q(patient__name__icontains=query) | Q(patient__phone__icontains=query)
        )
    return render(request, 'clinic/doctor_dashboard.html', {'queue': queue})


@login_required(login_url='login')
def save_consultation(request, visit_id):
    if request.method == 'POST':
        visit = get_object_or_404(VisitQueue, id=visit_id)

        age_sex = (request.POST.get('age_sex') or '').strip()
        vitals = (request.POST.get('vitals') or '').strip()
        clinical_history = (request.POST.get('clinical_history') or '').strip()
        findings = (request.POST.get('findings') or '').strip()
        impression = (request.POST.get('impression') or '').strip()
        meds = (request.POST.get('meds') or '').strip()
        expert_suggestion = (request.POST.get('expert_suggestion') or '').strip()
        doctor_name = (request.POST.get('doctor_name') or '').strip()

        combined_findings = "\n".join(
            part for part in [
                f"Umri/Jinsia: {age_sex}" if age_sex else "",
                f"BP/Uzito: {vitals}" if vitals else "",
                f"Clinical History: {clinical_history}" if clinical_history else "",
                f"Diagnostic Findings: {findings}" if findings else "",
                f"Impression: {impression}" if impression else "",
                f"Expert Suggestion: {expert_suggestion}" if expert_suggestion else "",
                f"Daktari: {doctor_name}" if doctor_name else "",
            ]
            if part
        )

        DoctorConsultation.objects.create(
            visit=visit,
            patient=visit.patient,
            clinical_findings=combined_findings,
            prescribed_medicines=meds,
        )
        visit.status = 'Pharmacy'
        visit.save()
        messages.success(request, "Fomu imehifadhiwa na kupelekwa Famasi.")
        return redirect('doctor_dashboard')
    return redirect('doctor_dashboard')


# --- FAMASI (PHARMACY) ---
@login_required(login_url='login')
def pharmacy_dashboard(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    pending_payments = (
        DoctorConsultation.objects.select_related('patient', 'visit')
        .filter(visit__status='Pharmacy')
        .order_by('-created_at')
    )
    medicines = MedicineInventory.objects.filter(stock_quantity__gt=0).order_by('name')
    return render(
        request,
        'clinic/pharmacy_dashboard.html',
        {
            'pending_payments': pending_payments,
            'medicines': medicines,
        },
    )


@login_required(login_url='login')
def pharmacy_stock(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()
        qty = int(request.POST.get('qty') or 0)
        cost_price = Decimal(request.POST.get('cost_price') or '0.00')
        price = Decimal(request.POST.get('price') or '0.00')
        pv = Decimal(request.POST.get('pv') or '0.00')

        if name:
            MedicineInventory.objects.create(
                name=name,
                stock_quantity=qty,
                cost_price=cost_price,
                price=price,
                pv_points=pv,
            )
            messages.success(request, f"Dawa '{name}' imeongezwa stoo!")
        return redirect('pharmacy_stock')

    medicines = MedicineInventory.objects.order_by('name')
    return render(request, 'clinic/pharmacy_stock.html', {'medicines': medicines})


@login_required(login_url='login')
def pharmacy_history(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')
    sales = (
        DailySale.objects.select_related('patient', 'consultation')
        .prefetch_related('items__medicine')
        .order_by('-created_at')
    )
    return render(request, 'clinic/pharmacy_history.html', {'sales': sales})


@login_required(login_url='login')
def complete_payment(request, consultation_id):
    if request.method == 'POST':
        consultation = get_object_or_404(DoctorConsultation, id=consultation_id)
        med_ids = request.POST.getlist('medicine_id[]')
        qtys = request.POST.getlist('quantity[]')
        paid_raw = (request.POST.get('cost') or '').strip()

        computed_cost = Decimal('0.00')
        total_pv = Decimal('0.00')
        dispensed_lines = []
        selected_pairs = []

        with transaction.atomic():
            for med_id, qty_raw in zip(med_ids, qtys):
                if not med_id:
                    continue
                qty = max(1, int(qty_raw or 1))
                med = get_object_or_404(MedicineInventory, id=med_id)
                if med.stock_quantity < qty:
                    messages.error(request, f"Stock ya {med.name} haitoshi (imebaki {med.stock_quantity}).")
                    return redirect('pharmacy_dashboard')

                med.stock_quantity -= qty
                med.save()

                computed_cost += med.price * qty
                total_pv += med.pv_points * qty
                dispensed_lines.append(f"{med.name} x{qty}")
                selected_pairs.append((med, qty))

            if paid_raw:
                amount_paid = Decimal(paid_raw)
            else:
                amount_paid = computed_cost

            if not selected_pairs:
                total_pv = Decimal(request.POST.get('pv') or '0.00')

            consultation.total_cost = amount_paid
            consultation.pv_points = total_pv
            consultation.save()

            sale = DailySale.objects.create(
                patient=consultation.patient,
                consultation=consultation,
                amount_paid=amount_paid,
                pv_earned=total_pv,
            )

            for med, qty in selected_pairs:
                SaleItem.objects.create(
                    sale=sale,
                    medicine=med,
                    quantity=qty,
                    unit_price=med.price,
                    unit_pv=med.pv_points,
                )

            consultation.visit.status = 'Completed'
            consultation.visit.save()

        meds_summary = ", ".join(dispensed_lines) if dispensed_lines else (consultation.prescribed_medicines or '')
        msg = (
            f"Asante {consultation.patient.name}. Malipo ya Dawa TSh {amount_paid:,.0f} "
            f"(PV {total_pv}) yamepokelewa. {meds_summary} Karibu UZAZI CARE CENTER.\n"
            f"WhatsApp: +255 750825834"
        )
        ok, detail = send_nextsms(consultation.patient.phone, msg)
        if ok:
            messages.success(request, "Malipo yamekamilika, stock imepungua, na Risiti imetumwa!")
        else:
            messages.warning(request, f"Malipo yamekamilika, lakini SMS haijatumwa ({detail}).")
        return redirect('pharmacy_dashboard')
    return redirect('pharmacy_dashboard')


# --- RIPOTI ZA MAUZO & PV ---
@login_required(login_url='login')
def sales_report(request):
    if not request.user.is_superuser:
        return redirect('doctor_dashboard')

    today = timezone.localdate()
    period = (request.GET.get('period') or 'month').strip()
    selected_date_str = (request.GET.get('date') or today.strftime('%Y-%m-%d')).strip()
    selected_month = (request.GET.get('month') or today.strftime('%Y-%m')).strip()

    BOOKING_SALE_AMOUNT = Decimal('10000.00')

    if period == 'day':
        try:
            target_date = timezone.datetime.strptime(selected_date_str, '%Y-%m-%d').date()
        except ValueError:
            target_date = today
        start_date = end_date = target_date
        period_label = f"Siku: {target_date.strftime('%d %b %Y')}"
    elif period == 'week':
        start_date = today - timedelta(days=6)
        end_date = today
        period_label = f"Wiki (Siku 7): {start_date.strftime('%d %b')} - {end_date.strftime('%d %b %Y')}"
    else:
        period = 'month'
        try:
            year_s, month_s = selected_month.split('-')
            year_i, month_i = int(year_s), int(month_s)
            start_date = timezone.datetime(year_i, month_i, 1).date()
            if month_i == 12:
                end_date = timezone.datetime(year_i, 12, 31).date()
            else:
                end_date = timezone.datetime(year_i, month_i + 1, 1).date() - timedelta(days=1)
        except Exception:
            selected_month = today.strftime('%Y-%m')
            start_date = today.replace(day=1)
            end_date = today
        period_label = f"Mwezi: {selected_month}"

    appointments_qs = Appointment.objects.select_related('patient').filter(
        appointment_date__gte=start_date,
        appointment_date__lte=end_date,
    ).order_by('-appointment_date', '-appointment_time')

    booking_count = appointments_qs.count()
    booking_total = BOOKING_SALE_AMOUNT * booking_count

    sales_qs = (
        DailySale.objects.select_related('patient', 'consultation')
        .prefetch_related('items__medicine')
        .filter(
            created_at__date__gte=start_date,
            created_at__date__lte=end_date,
        )
        .order_by('-created_at')
    )

    pharmacy_agg = sales_qs.aggregate(
        total_amount=Sum('amount_paid'),
        total_pv=Sum('pv_earned'),
    )
    pharmacy_total = pharmacy_agg['total_amount'] or Decimal('0.00')
    total_pv = pharmacy_agg['total_pv'] or Decimal('0.00')

    items_qs = SaleItem.objects.select_related('medicine', 'sale').filter(
        sale__created_at__date__gte=start_date,
        sale__created_at__date__lte=end_date,
    )

    medicine_breakdown = {}
    for item in items_qs:
        med_name = item.medicine.name
        if med_name not in medicine_breakdown:
            medicine_breakdown[med_name] = {
                'name': med_name,
                'qty': 0,
                'amount': Decimal('0.00'),
                'pv': Decimal('0.00'),
            }
        medicine_breakdown[med_name]['qty'] += item.quantity
        medicine_breakdown[med_name]['amount'] += item.unit_price * item.quantity
        medicine_breakdown[med_name]['pv'] += item.unit_pv * item.quantity

    grand_total = booking_total + pharmacy_total

    context = {
        'period': period,
        'period_label': period_label,
        'selected_date': selected_date_str,
        'selected_month': selected_month,
        'booking_count': booking_count,
        'booking_unit_price': BOOKING_SALE_AMOUNT,
        'booking_total': booking_total,
        'pharmacy_total': pharmacy_total,
        'grand_total': grand_total,
        'total_pv': total_pv,
        'appointments': appointments_qs,
        'sales': sales_qs,
        'medicine_breakdown': sorted(medicine_breakdown.values(), key=lambda x: x['pv'], reverse=True),
    }
    return render(request, 'clinic/sales_report.html', context)