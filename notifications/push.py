import requests
from django.conf import settings
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

from accounts.models import ExpoPushToken, FCMPushToken


class UserNotificationPush:
    def __init__(self):
        self.fcm = None
        if settings.FCM_USE_V1 and settings.FCM_PROJECT_ID:
            try:
                credentials = Credentials.from_service_account_file(
                    settings.FCM_SERVICE_ACCOUNT_JSON_PATH,
                    scopes=['https://www.googleapis.com/auth/firebase.messaging'],
                )
                self.fcm = AuthorizedSession(credentials)
            except (OSError, ValueError, GoogleAuthError):
                pass

    def send(self, notification, data):
        payload = {'type': notification.type, **data}
        if self.fcm:
            accepted = False
            endpoint = f'https://fcm.googleapis.com/v1/projects/{settings.FCM_PROJECT_ID}/messages:send'
            for token, platform in FCMPushToken.objects.filter(
                user_id=notification.user_id
            ).values_list('token', 'platform'):
                message = {
                    'token': token,
                    'notification': {'title': notification.title, 'body': notification.message},
                    'data': payload,
                }
                if platform == 'ios':
                    message['apns'] = {'payload': {'aps': {'sound': 'default'}}}
                elif platform == 'android':
                    message['android'] = {'notification': {'channel_id': 'default'}}
                try:
                    response = self.fcm.post(endpoint, json={'message': message}, timeout=10)
                    accepted = response.ok or accepted
                except (requests.RequestException, GoogleAuthError):
                    continue
            if accepted:
                return True

        tokens = list(ExpoPushToken.objects.filter(
            user_id=notification.user_id,
        ).values_list('token', flat=True))
        accepted = False
        for start in range(0, len(tokens), 100):
            messages = [
                {
                    'to': token, 'title': notification.title, 'body': notification.message,
                    'sound': 'default', 'channelId': 'default', 'data': payload,
                }
                for token in tokens[start:start + 100]
            ]
            try:
                response = requests.post(
                    'https://exp.host/--/api/v2/push/send', json=messages, timeout=10,
                )
                response.raise_for_status()
                result = response.json()
                tickets = result.get('data') if isinstance(result, dict) else None
                if isinstance(tickets, list):
                    accepted |= any(isinstance(ticket, dict) and ticket.get('status') == 'ok' for ticket in tickets)
            except (requests.RequestException, ValueError):
                continue
        return accepted


class MembershipReminderPush(UserNotificationPush):
    def send(self, notification):
        return super().send(notification, {'kind': 'membership_expiry'})
