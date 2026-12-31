"""Sales, installments and payment endpoints (spec 6.4)."""
from django.db import transaction
from django.db.models import F
from django.utils.dateparse import parse_date
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from ..activity import log_activity
from ..dates import filter_local_dates
from ..models import (
    ActivityLog,
    Installment,
    Item,
    LotAllocation,
    Payment,
    RoleConstants,
    Sale,
    SaleItem,
    StockLot,
    StockMovement,
)
from ..permissions import IsCashierOrAbove, IsManagerOrAbove
from ..serializers import (
    InstallmentPaymentSerializer,
    PaymentSerializer,
    SaleCreateSerializer,
    SaleCustomerSerializer,
    SaleDetailSerializer,
    SaleListSerializer,
)
from ..viewsets import TenantModelViewSet


class SaleViewSet(TenantModelViewSet):
    """Sales with itemized lines, FIFO costing and installment split.

    - ``POST /api/sales/`` — create via :class:`SaleCreateSerializer`
      (calls :func:`core.services.record_sale`).
    - ``GET  /api/sales/{id}/`` — detail with items/installments/payments.
    """

    queryset = Sale.objects.select_related(
        'business', 'branch', 'customer', 'created_by', 'guarantor_1', 'guarantor_2'
    ).prefetch_related('items', 'installments', 'payments').all()
    permission_classes = [IsCashierOrAbove]
    filter_backends = [
        DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter,
    ]
    filterset_fields = ['status', 'branch', 'customer', 'created_by', 'is_single_payment']
    search_fields = ['invoice_no', 'customer__name', 'customer__phone']
    ordering_fields = ['created_at', 'invoice_no']
    # Sales are immutable financial records: create via POST, change state only
    # through the pay_installment / customer / cancel actions. Generic PUT/PATCH/DELETE
    # would let any staff member rewrite totals or erase invoices (B-05).
    http_method_names = ['get', 'post', 'head', 'options']

    def get_queryset(self):
        qs = super().get_queryset()
        # Granular list filters (each ignored when absent or invalid)
        qp = self.request.query_params
        customer_name = qp.get('customer_name')
        if customer_name:
            qs = qs.filter(customer__name__icontains=customer_name)
        customer_phone = qp.get('customer_phone')
        if customer_phone:
            qs = qs.filter(customer__phone__icontains=customer_phone)
        customer_nic = qp.get('customer_nic')
        if customer_nic:
            qs = qs.filter(customer__nic__icontains=customer_nic)
        # Sales with a line for a matching product. Both texts must match the
        # same line; the subquery keeps each sale to one row.
        lines = SaleItem.objects.filter(business=self.request.user.business)
        product_filters = {
            lookup: qp.get(param, '').strip()
            for param, lookup in (
                ('item_code', 'item__code__icontains'),
                ('item_name', 'item__name__icontains'),
            )
            if qp.get(param, '').strip()
        }
        if product_filters:
            qs = qs.filter(pk__in=lines.filter(**product_filters).values('sale_id'))
        for param, bound in (('date_from', 'start'), ('date_to', 'end')):
            try:
                day = parse_date(qp.get(param) or '')
            except ValueError:
                continue
            if day is not None:
                qs = filter_local_dates(qs, 'created_at', **{bound: day})
        paid_status = qp.get('paid_status')
        if paid_status == 'fully_paid':
            qs = qs.filter(remaining_cost__lte=0)
        elif paid_status == 'outstanding':
            qs = qs.filter(remaining_cost__gt=0)
        # any other value: ignore (no filter)
        return qs

    def get_serializer_class(self):
        if self.action == 'list':
            return SaleListSerializer
        return SaleDetailSerializer

    def create(self, request, *args, **kwargs):
        ser = SaleCreateSerializer(
            data=request.data, context={'request': request}
        )
        ser.is_valid(raise_exception=True)
        sale = ser.save()
        return Response(
            SaleDetailSerializer(sale, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=['post'])
    def pay_installment(self, request, pk=None):
        """Record a payment against one of the sale's installments."""
        sale = self.get_object()
        installment_id = request.data.get('installment')
        try:
            installment = Installment.objects.get(
                id=installment_id, sale=sale, business=request.user.business
            )
        except Installment.DoesNotExist:
            return Response(
                {'detail': 'Installment not found on this sale.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        ser = InstallmentPaymentSerializer(
            data=request.data, context={'request': request}
        )
        ser.is_valid(raise_exception=True)
        ser.save()
        # self.get_object() returned a pre-payment snapshot; fetch the current
        # row so the response reflects the recorded payment.
        sale.refresh_from_db()
        sale._prefetched_objects_cache = {}
        return Response(
            SaleDetailSerializer(sale, context={'request': request}).data
        )

    @action(
        detail=True, methods=['post'], url_path='customer',
        permission_classes=[IsManagerOrAbove],
    )
    def change_customer(self, request, pk=None):
        """Move the sale to another customer (manager+). Amounts, stock and
        payments stay the same; the change is logged."""
        sale = self.get_object()
        with transaction.atomic():
            # The lock keeps a concurrent cancel from interleaving.
            sale = Sale.objects.select_for_update().get(pk=sale.pk)
            if sale.status == Sale.CANCELLED:
                return Response(
                    {'detail': 'A cancelled sale cannot be changed.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            ser = SaleCustomerSerializer(
                data=request.data, context={'request': request, 'sale': sale}
            )
            ser.is_valid(raise_exception=True)
            old, new = sale.customer, ser.validated_data['customer']
            if old != new:
                sale.customer = new
                sale.save(update_fields=['customer'])
                log_activity(
                    request.user, ActivityLog.EDIT, 'SALE',
                    record_id=sale.pk, label=sale.invoice_no,
                    details=(
                        f'customer: {old.name if old else "walk-in"} → '
                        f'{new.name if new else "walk-in"}'
                    ),
                )
        return Response(
            SaleDetailSerializer(sale, context={'request': request}).data
        )

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Cancel a sale: reverse FIFO lot allocations, restore stock, create reversing movements.

        Only business_admin and manager may cancel; cashier receives 403.
        If sale is already cancelled, returns 400.
        Response mirrors pay_installment: refreshed SaleDetailSerializer.
        """
        sale = self.get_object()

        # Role gate: only business_admin and manager
        user_role = request.user.role
        if user_role not in (RoleConstants.BUSINESS_ADMIN, RoleConstants.MANAGER):
            return Response(
                {'detail': 'Only managers and admins can cancel sales.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Already cancelled?
        if sale.status == Sale.CANCELLED:
            return Response(
                {'detail': 'Sale is already cancelled.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            # Re-read under a row lock: a concurrent cancel or payment must
            # not interleave with the stock reversal (B-06 / B-10).
            sale = Sale.objects.select_for_update().get(pk=sale.pk)
            if sale.status == Sale.CANCELLED:
                return Response(
                    {'detail': 'Sale is already cancelled.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            self._reverse_stock(sale, request.user)
            log_activity(
                request.user, ActivityLog.CANCEL, 'SALE',
                record_id=sale.pk, label=sale.invoice_no,
                details=(
                    f'total {sale.total_cost}; balance {sale.remaining_cost}; '
                    f'customer {sale.customer.name if sale.customer else "walk-in"}; '
                    f'sold by {sale.created_by.username if sale.created_by else "-"}'
                ),
            )
            sale.status = Sale.CANCELLED
            sale.remaining_cost = 0
            sale.save(update_fields=['status', 'remaining_cost'])

        # Return refreshed sale detail (mirror pay_installment)
        sale.refresh_from_db()
        sale._prefetched_objects_cache = {}
        return Response(
            SaleDetailSerializer(sale, context={'request': request}).data
        )

    @staticmethod
    def _reverse_stock(sale, user):
        """Put every sold unit back into the lots it came from."""
        for sale_item in sale.items.select_related('item').all():
            # Restore lot quantities
            for allocation in sale_item.allocations.all():
                StockLot.objects.filter(pk=allocation.stock_lot_id).update(
                    quantity_remaining=F('quantity_remaining') + allocation.quantity
                )

            # Restore item stock_quantity
            Item.objects.filter(pk=sale_item.item_id).update(
                stock_quantity=F('stock_quantity') + sale_item.quantity
            )

            # Create reversing StockMovement (type ADJUST with positive quantity)
            StockMovement.objects.create(
                business=sale.business,
                branch=sale.branch,
                item=sale_item.item,
                type=StockMovement.ADJUST,
                quantity=sale_item.quantity,
                reference=sale.invoice_no,
                note=f'Cancelled sale {sale.invoice_no}',
                created_by=user,
            )


class PaymentViewSet(TenantModelViewSet):
    """Read-only payment registry (all business roles may read)."""

    queryset = Payment.objects.select_related(
        'business', 'sale', 'installment', 'cash_account', 'received_by'
    ).all()
    serializer_class = PaymentSerializer
    permission_classes = [IsCashierOrAbove]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['sale', 'installment', 'method', 'cash_account']
    ordering_fields = ['created_at']
    http_method_names = ['get']