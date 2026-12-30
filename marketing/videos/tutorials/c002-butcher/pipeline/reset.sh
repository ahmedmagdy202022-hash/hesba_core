cd /tmp/claude-0/s/579013093282/scratchpad/tut_main && python3 manage.py shell -v0 -c "
from django.contrib.auth import get_user_model
from accounts.models import UserProfile
u=get_user_model().objects.get(username='owner.demo'); u.set_password('Mo2aqat#2026'); u.save()
p=UserProfile.objects.get(user=u); p.must_change_password=True; p.save()
from django.contrib.sessions.models import Session; Session.objects.all().delete()
print('reset ok')"
