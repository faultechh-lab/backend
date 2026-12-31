from .models import Company, DefinedDevice, PlanType


def membership_access_ends_at(user):
    if user.membership_type != PlanType.TEAM:
        return user.membership_expires_at

    company = Company.objects.filter(user=user).first()
    if company is None:
        device = DefinedDevice.objects.filter(user=user).select_related('company').first()
        company = device.company if device else None
    return company.membership_expires_at if company else None
