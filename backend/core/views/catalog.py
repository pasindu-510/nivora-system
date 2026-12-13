"""Catalog endpoints: categories, brands, items (spec 6.3)."""
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Exists, F, OuterRef
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from .. import services
from ..activity import label_of, log_activity
from ..models import (
    ActivityLog, Brand, Category, Item, PurchaseItem, StockLot, StockMovement,
)
from ..permissions import IsCashierOrAbove, IsManagerOrAbove
from ..serializers import (
    BrandSerializer,
    CategorySerializer,
    ItemCreateSerializer,
    ItemDetailSerializer,
    ItemListSerializer,
)
from ..viewsets import TenantModelViewSet


class CategoryViewSet(TenantModelViewSet):
    """Business-scoped category CRUD (manager+; readable by all business roles)."""

    queryset = Category.objects.select_related('business', 'parent').all()
    serializer_class = CategorySerializer
    limit_field = 'max_categories'
    limit_label = 'Category'
    search_fields = ['name']
    ordering_fields = ['name', 'created_at']

    def get_permissions(self):
        if self.action in ('create', 'update', 'partial_update', 'destroy'):
            return [IsManagerOrAbove()]
        return [IsCashierOrAbove()]


class BrandViewSet(TenantModelViewSet):
    """Business-scoped brand CRUD."""

    queryset = Brand.objects.select_related('business').all()
    serializer_class = BrandSerializer
    limit_field = 'max_brands'
    limit_label = 'Brand'
    search_fields = ['name']
    ordering_fields = ['name', 'created_at']

    def get_permissions(self):
        if self.action in ('create', 'update', 'partial_update', 'destroy'):
            return [IsManagerOrAbove()]
        return [IsCashierOrAbove()]


class ItemViewSet(TenantModelViewSet):
    """Business-scoped item CRUD with code uniqueness per tenant.

    List responses use :class:`ItemListSerializer`; the detail view adds
    timestamps.  Managers may write; every business role may read.
    """

    limit_field = 'max_items'
    limit_label = 'Product'
    protected_delete_message = (
        'This product has sale or purchase history and cannot be deleted. '
        'Deactivate it instead.'
    )
    queryset = Item.objects.select_related(
        'business', 'category', 'brand'
    ).prefetch_related('lots__branch').all()
    serializer_class = ItemDetailSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['category', 'brand', 'is_active', 'low_stock_threshold']
    search_fields = ['code', 'name']
    ordering_fields = ['code', 'name', 'cost_price', 'selling_price', 'stock_quantity']

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get('low_stock') == 'true':
            qs = qs.filter(stock_quantity__lte=F('low_stock_threshold'))
        # Only products that have had a purchase or opening stock entry.
        if self.request.query_params.get('stocked') == 'true':
            qs = qs.filter(Exists(StockLot.objects.filter(
                item=OuterRef('pk'), quantity_total__gt=0,
                source__in=services.STOCK_IN_SOURCES,
            )))
        max_stock = self.request.query_params.get('max_stock')
        if max_stock:
            if not max_stock.isdecimal():
                raise ValidationError({'max_stock': 'Enter a whole number of 0 or more.'})
            qs = qs.filter(stock_quantity__lte=int(max_stock))
        # Products ever received from this supplier.
        supplier = self.request.query_params.get('supplier')
        if supplier:
            if not supplier.isdecimal():
                raise ValidationError({'supplier': 'Enter an id.'})
            qs = qs.filter(Exists(PurchaseItem.objects.filter(
                item=OuterRef('pk'), received_quantity__gt=0,
                purchase__supplier_id=supplier,
            )))
        return qs

    def get_serializer_class(self):
        if self.action == 'create':
            return ItemCreateSerializer
        if self.action == 'list':
            return ItemListSerializer
        return ItemDetailSerializer

    def get_permissions(self):
        if self.action in ('create', 'update', 'partial_update', 'destroy', 'adjust'):
            return [IsManagerOrAbove()]
        return [IsCashierOrAbove()]

    @transaction.atomic
    @action(detail=True, methods=['post'])
    def adjust(self, request, pk=None):
        """Manually correct stock for an item (manager+).

        Payload: ``{"quantity": -3, "note": "damaged", "branch": 1}``. A positive
        adjustment may give ``unit_cost``; it defaults to the item's last cost.
        A positive quantity opens an ADJUSTMENT FIFO lot; either sign records
        the matching audit movement, so the correction stays traceable.
        """
        item = self.get_object()
        try:
            quantity = int(request.data.get('quantity'))
        except (TypeError, ValueError):
            return Response(
                {'detail': 'quantity must be an integer.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if quantity == 0:
            return Response(
                {'detail': 'quantity cannot be zero.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reason = request.data.get('note', '')

        unit_cost = item.cost_price
        raw_cost = request.data.get('unit_cost')
        if quantity > 0 and raw_cost not in (None, ''):
            try:
                unit_cost = Decimal(str(raw_cost)).quantize(Decimal('0.01'))
                valid = Decimal(0) <= unit_cost < Decimal('10000000000')
            except InvalidOperation:
                valid = False
            if not valid:
                return Response(
                    {'unit_cost': 'Enter a cost of 0 or more.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # StockLot.branch and StockMovement.branch are NOT NULL, and stock is
        # tracked per branch, so an adjustment must name one explicitly.
        branch_id = request.data.get('branch')
        if branch_id in (None, ''):
            return Response(
                {'branch': 'A branch is required for a stock adjustment.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        branch = item.business.branchs.filter(pk=branch_id).first()
        if branch is None:
            return Response(
                {'branch': 'Unknown branch for this business.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if quantity > 0:
            StockLot.objects.create(
                business=item.business,
                branch=branch,
                item=item,
                quantity_total=quantity,
                quantity_remaining=quantity,
                unit_cost=unit_cost,
                source=StockLot.ADJUSTMENT,
                reference=reason,
            )
        else:
            # Write-off: remove the units from this branch's FIFO lots so the
            # lots and stock_quantity stay in step (B-08). Refuse to go below
            # zero instead of silently creating negative stock.
            allocations, _cost, ok = services.allocate_fifo(
                item.business, item, -quantity, branch
            )
            if not ok:
                return Response(
                    {'quantity': f'Not enough stock of {item.code} at {branch.name} '
                                 f'to write off {-quantity} units.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            for lot, take in allocations:
                StockLot.objects.filter(pk=lot.pk).update(
                    quantity_remaining=F('quantity_remaining') - take
                )
        Item.objects.filter(pk=item.pk).update(stock_quantity=F('stock_quantity') + quantity)
        item.refresh_from_db(fields=['stock_quantity'])
        StockMovement.objects.create(
            business=item.business,
            branch=branch,
            item=item,
            type=StockMovement.ADJUST,
            quantity=quantity,
            reference=f'ADJ {item.code}',
            note=reason,
            created_by=request.user,
        )
        log_activity(
            request.user, ActivityLog.EDIT, 'PRODUCT',
            record_id=item.pk, label=label_of(item),
            details=(f'stock adjusted by {quantity:+d} at {branch.name}, now '
                     f'{item.stock_quantity}. {reason}').strip(),
        )
        return Response({'item_id': item.id, 'new_stock': item.stock_quantity})

    @transaction.atomic
    def perform_create(self, serializer):
        """Save the item, then seed its opening FIFO lot atomically."""
        validated = serializer.validated_data
        opening_stock = validated.pop('opening_stock', None)
        opening_branch = validated.pop('opening_branch', None)
        opening_unit_cost = validated.pop('opening_unit_cost', None)
        super().perform_create(serializer)
        if opening_stock is None:
            return
        item = serializer.instance
        StockLot.objects.create(
            business=item.business,
            branch=opening_branch,
            item=item,
            quantity_total=opening_stock,
            quantity_remaining=opening_stock,
            unit_cost=opening_unit_cost or item.cost_price,
            source=StockLot.OPENING,
            reference='OPENING',
        )
        item.stock_quantity = opening_stock
        item.save(update_fields=['stock_quantity'])
        StockMovement.objects.create(
            business=item.business,
            branch=opening_branch,
            item=item,
            type=StockMovement.IN,
            quantity=opening_stock,
            reference='OPENING',
            created_by=self.request.user,
        )
