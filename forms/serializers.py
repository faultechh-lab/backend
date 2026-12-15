from rest_framework import serializers
from .models import Form, FormImage, Report, BlockedUser
from accounts.models import User

class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'username', 'avatar']

class FormImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = FormImage
        fields = '__all__'

class FormSerializer(serializers.ModelSerializer):
    images = FormImageSerializer(many=True, read_only=True)
    user = UserSerializer(read_only=True)
    class Meta:
        model = Form
        exclude = ('reply', 'replied_at')

class MyFormSerializer(FormSerializer):
    class Meta:
        model = Form
        fields = '__all__'

class FormReplySerializer(serializers.Serializer):
    reply = serializers.CharField(max_length=5000)

class ReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = Report
        fields = '__all__'
        read_only_fields = ['user', 'created_at']

class BlockedUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = BlockedUser
        fields = '__all__'
        read_only_fields = ['blocker', 'created_at']
