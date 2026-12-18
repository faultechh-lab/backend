from decimal import Decimal, InvalidOperation
import logging

from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions
from .models import Product,  Payment, Order,OrderNotification,IbanNumber
from .serializers import ProductSerializer, PaymentSerializer, OrderSerializer, OrderNotificationSerializer,IbanNumberSerializer
import random
from django.db import transaction
from django.core.mail import send_mail
from django.conf import settings
from accounts.models import MembershipChoices, PlanType, User
from .membership_checkout import available_products, checkout_price

logger = logging.getLogger(__name__)

# Create your views here.

class ProductListView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    def get(self, request):
        products = available_products(request.user).order_by("id")
        serializer = ProductSerializer(products, many=True, context={"now": timezone.now()})
        return Response(serializer.data, status=status.HTTP_200_OK)

class IbanNumberView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    def get(self, request):
        products = IbanNumber.objects.all()
        serializer = IbanNumberSerializer(products, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

class PaymentCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    def post(self, request):
        """Create a payment intent/record for a product and quantity."""
        product_id = request.data.get('product') or request.data.get('product_id')
        amount = request.data.get('amount')
        pay_type = request.data.get('type') or 'CREDIT_CARD'
        if not product_id:
            return Response({'detail': 'product_id gerekli'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            product = available_products(request.user).get(pk=product_id, is_renewal=False)
        except Product.DoesNotExist:
            return Response({'detail': 'Ürün bulunamadı'}, status=status.HTTP_404_NOT_FOUND)
        # Eğer amount verilmemişse indirimi varsa onu, yoksa ürün fiyatını kullan
        try:
            amount_val = checkout_price(product, timezone.now())
            if product.type == PlanType.TEAM and amount is not None:
                amount_val = float(amount)
        except Exception:
            return Response({'detail': 'amount geçersiz'}, status=status.HTTP_400_BAD_REQUEST)

        payment = Payment.objects.create(user=request.user, product=product, amount=amount_val, type=pay_type)
        return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

class OrderCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    def post(self, request):
        """Create an order from an existing payment record."""
        payment_id = request.data.get('payment') or request.data.get('payment_id')
        if not payment_id:
            return Response({'detail': 'payment_id gerekli'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            payment = Payment.objects.get(pk=payment_id, user=request.user)
        except Payment.DoesNotExist:
            return Response({'detail': 'Ödeme bulunamadı'}, status=status.HTTP_404_NOT_FOUND)
        order_number = f"{random.randint(0, 999999):06d}"
        order = Order.objects.create(
            user=request.user,
            payment=payment,
            product=payment.product,
            quantity=1,
            total_price=payment.amount,
            number=order_number,
        )
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)

class OrderNotificationCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    def post(self, request):
        product_id = request.data.get('product') or request.data.get('product_id')
        number = request.data.get('order_number') or request.data.get('number') or request.data.get('code')
        serializer = OrderNotificationSerializer(data={
            'product': product_id,
            'order_number': number,
            'quantity': request.data.get('quantity', 1),
        })
        serializer.is_valid(raise_exception=True)
        product = serializer.validated_data['product']
        quantity = serializer.validated_data['quantity']
        if quantity < 1 or (product.type == PlanType.INDIVIDUAL and quantity != 1):
            return Response({'detail': 'Geçersiz adet.'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            orders = OrderNotification.objects.filter(user=user, product=product)
            existing = orders.filter(order_number=serializer.validated_data['order_number']).first()
            if existing:
                if request.data.get('resend') is True and existing.status == 'PENDING':
                    transaction.on_commit(lambda: self._send_notification_email(user, existing), robust=True)
                return Response(OrderNotificationSerializer(existing).data)
            if not available_products(user).filter(pk=product.pk).exists():
                return Response({'detail': 'Bu üyelik kartı hesabınıza uygun değil.'}, status=status.HTTP_400_BAD_REQUEST)
            if product.type == PlanType.INDIVIDUAL and orders.filter(status='PENDING').exists():
                return Response({'detail': 'Onay bekleyen bir ödeme bildiriminiz var.'}, status=status.HTTP_409_CONFLICT)

            total = checkout_price(product, timezone.now()) * quantity
            if total > Decimal('99999999.99'):
                return Response({'detail': 'Ödeme tutarı geçersiz.'}, status=status.HTTP_400_BAD_REQUEST)
            expected = request.data.get('expected_amount')
            if expected is not None:
                try:
                    matches_price = Decimal(str(expected)) == total
                except InvalidOperation:
                    matches_price = False
                if not matches_price:
                    return Response({
                        'detail': 'Ödeme tutarı değişti. Üyelik ekranını yenileyin. Transfer yaptıysanız destekle iletişime geçin.',
                    }, status=status.HTTP_409_CONFLICT)
            instance = serializer.save(user=user, amount=total, is_renewal=product.is_renewal)
            transaction.on_commit(lambda: self._send_notification_email(user, instance), robust=True)
        return Response(OrderNotificationSerializer(instance).data, status=status.HTTP_201_CREATED)

    def _send_notification_email(self, user, notification):
        if not notification.is_renewal and user.membership_status != MembershipChoices.FREE:
            return

        sender = getattr(settings, 'DEFAULT_FROM_EMAIL', None) or getattr(settings, 'EMAIL_HOST_USER', None)
        recipient = getattr(settings, 'ORDER_NOTIFICATION_EMAIL', None) or sender
        if not recipient:
            return

        label = 'Üyelik Uzatma Ödeme Bildirimi' if notification.is_renewal else 'Yeni Ödeme Bildirimi'
        lines = [
            f'Kullanıcı: {user.username}',
            f'E-posta: {user.email}',
            f'Ürün: {notification.product.title}',
            f'Adet: {notification.quantity}',
            f'Referans: {notification.order_number}',
        ]
        if notification.amount is not None:
            lines.append(f'Tutar: {notification.amount:.2f} TL')
        try:
            send_mail(f'{label} - {notification.order_number}', '\n'.join(lines), sender, [recipient])
        except Exception:
            logger.exception('Could not send email for order notification %s', notification.pk)


class MyOrderNotificationView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    def get(self, request):        
        items = OrderNotification.objects.filter(user=request.user).select_related('product').order_by('-created_at')
        serializer = OrderNotificationSerializer(items, many=True)    
        return Response(serializer.data, status=status.HTTP_200_OK)



class PurchaseCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    def post(self, request):
        product_id = request.data.get('product') or request.data.get('product_id')
        amount = request.data.get('amount')
        pay_type = request.data.get('type') or 'CREDIT_CARD'
        if not product_id:
            return Response({'detail': 'product_id gerekli'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            product = available_products(request.user).get(pk=product_id, is_renewal=False)
        except Product.DoesNotExist:
            return Response({'detail': 'Ürün bulunamadı'}, status=status.HTTP_404_NOT_FOUND)
        # amount yoksa ürünün indirimli fiyatını, o da yoksa normal fiyatını kullan
        try:
            amount_val = checkout_price(product, timezone.now())
            if product.type == PlanType.TEAM and amount is not None:
                amount_val = float(amount)
        except Exception:
            return Response({'detail': 'amount geçersiz'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            payment = Payment.objects.create(user=request.user, product=product, amount=amount_val, type=pay_type)
            order_number = f"{random.randint(0, 999999):06d}"
            order = Order.objects.create(
                user=request.user,
                payment=payment,
                product=product,
                quantity=1,
                total_price=amount_val,
                number=order_number,
            )
        # Basit birleşik cevap: payment ve order
        return Response({
            'payment': PaymentSerializer(payment).data,
            'order': OrderSerializer(order).data,
        }, status=status.HTTP_201_CREATED)
