from django.db import models
from django.utils.translation import gettext_lazy

class User(models.Model):
    user_id = models.AutoField(primary_key=True)
    last_login = models.DateTimeField(null=True, blank=True)
    login = models.CharField(max_length=255, unique=True)
    password_hash = models.CharField(max_length=255)
    user_role = models.CharField(max_length=100)

    def __str__(self):
        return self.login

class UserSession(models.Model):
    session_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sessions')
    session_token = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)
    expires_at = models.DateTimeField()

class Student(models.Model):
    student_id = models.AutoField(primary_key=True)
    full_name = models.CharField(max_length=255)
    group_name = models.CharField(max_length=255)
    phone = models.CharField(max_length=20, null=True, blank=True)
    email = models.EmailField(null=True, blank=True)
    user = models.OneToOneField(User, on_delete=models.CASCADE, null=True, blank=True)

class Company(models.Model):
    company_id = models.AutoField(primary_key=True)
    company_name = models.CharField(max_length=255)
    address = models.CharField(max_length=255, null=True, blank=True)
    contact_person = models.CharField(max_length=255, null=True, blank=True)
    phone = models.CharField(max_length=20, null=True, blank=True)
    user = models.OneToOneField(User, on_delete=models.CASCADE, null=True, blank=True)

class Supervisor(models.Model):
    supervisor_id = models.AutoField(primary_key=True)
    full_name = models.CharField(max_length=255)
    position = models.CharField(max_length=255, null=True, blank=True)
    user = models.OneToOneField(User, on_delete=models.CASCADE, null=True, blank=True)

class Internship(models.Model):
    internship_id = models.AutoField(primary_key=True)
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='internships')
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='internships')
    supervisor = models.ForeignKey(Supervisor, on_delete=models.CASCADE, related_name='supervised_internships')
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=50, choices=[
        ('Zaplanowany', 'Zaplanowany'),
        ('W trakcie', 'W trakcie'),
        ('Zakończony', 'Zakończony'),
    ])

    def clean(self):
        if self.end_date and self.end_date < self.start_date:
            raise ValueError("End date must be after start date.")

class Diary(models.Model):
    diary_id = models.AutoField(primary_key=True)
    internship = models.ForeignKey(Internship, on_delete=models.CASCADE, related_name='diaries')
    entry_date = models.DateField()
    description = models.TextField()

class Evaluation(models.Model):
    evaluation_id = models.AutoField(primary_key=True)
    internship = models.OneToOneField(Internship, on_delete=models.CASCADE, related_name='evaluation')
    grade = models.IntegerField()
    comment = models.TextField(null=True, blank=True)
