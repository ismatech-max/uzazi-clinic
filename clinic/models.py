from decimal import Decimal
from django.db import models
from django.db.models import Max
from django.utils import timezone


class Patient(models.Model):
    patient_id_code = models.CharField(max_length=20, unique=True, blank=True, null=True)
    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=20, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if not self.patient_id_code:
            max_id = Patient.objects.aggregate(max_id=Max('id'))['max_id'] or 0
            next_id = max_id + 1
            candidate = f"UZ-{next_id:04d}"
            while Patient.objects.filter(patient_id_code=candidate).exclude(pk=self.pk).exists():
                next_id += 1
                candidate = f"UZ-{next_id:04d}"
            self.patient_id_code = candidate
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.patient_id_code})"


class Appointment(models.Model):
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE)
    appointment_date = models.DateField()
    appointment_time = models.TimeField(null=True, blank=True)
    booking_fee = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('19000.00'))
    status = models.CharField(max_length=50, default='Confirmed')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.patient.name} - {self.appointment_date}"


class VisitQueue(models.Model):
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE)
    visit_number = models.CharField(max_length=50, blank=True, null=True)
    status = models.CharField(max_length=50, default='Waiting')
    balance_paid = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if not self.visit_number:
            last_visit = VisitQueue.objects.order_by('-id').first()
            next_v = (last_visit.id + 1) if last_visit else 1
            self.visit_number = f"VIS-{timezone.now().year}-{next_v:06d}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.visit_number} - {self.patient.name}"


class MedicineInventory(models.Model):
    name = models.CharField(max_length=200)
    stock_quantity = models.IntegerField(default=0)
    cost_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))  # Bei ya kununulia
    price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))       # Bei ya kuuzia
    pv_points = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    image = models.ImageField(upload_to='medicines/', blank=True, null=True)
    last_updated = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class DoctorConsultation(models.Model):
    visit = models.OneToOneField(VisitQueue, on_delete=models.CASCADE)
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE)
    clinical_findings = models.TextField(blank=True, null=True)
    prescribed_medicines = models.TextField(blank=True, null=True)
    total_cost = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    pv_points = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Consultation - {self.patient.name}"


class DailySale(models.Model):
    patient = models.ForeignKey(Patient, on_delete=models.SET_NULL, null=True)
    consultation = models.OneToOneField(DoctorConsultation, on_delete=models.CASCADE)
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2)
    pv_earned = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Sale - {self.amount_paid}"


class SaleItem(models.Model):
    sale = models.ForeignKey(DailySale, on_delete=models.CASCADE, related_name='items')
    medicine = models.ForeignKey(MedicineInventory, on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    unit_pv = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))

    def __str__(self):
        return f"{self.medicine.name} x{self.quantity}"