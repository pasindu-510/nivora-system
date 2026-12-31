"""Stock endpoints: stock in and its history, lots & movements (spec 6.6)."""
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import services
from ..dates import filter_local_dates
from ..models import PurchaseReceipt, StockLot, StockMovement
from ..permissions import IsBusinessAdmin, IsManagerOrAbove
from ..serializers import (
    StockInEditSerializer,
    StockInHistorySerializer,
    StockInSerializer,
    StockLotSerializer,
    StockMovementSerializer,
)
from ..viewsets import TenantModelViewSet


class StockInView(generics.GenericAPIView):
    """Stock entry and its history (manager+).

    - ``POST /api/stock-ins/`` — enter stock in one step.
    - ``GET  /api/stock-ins/`` — past stock-ins, newest first. Filters:
      ``item, branch, supplier, source, from, to``, and by part of the text
      ``item_code, item_name, order_no, reference`` (receipt number).
    """

    permission_classes = [IsManagerOrAbove]

    def get(self, request):
        business = request.user.business
        qs = StockLot.objects.filter(
            business=business, source__in=services.STOCK_IN_SOURCES,
        ).select_related('item', 'branch').order_by('-received_at', '-id')

        params = request.query_params
        for name in ('item', 'branch', 'supplier'):
            value = params.get(name)
            if not value:
                continue
            if not value.isdigit():
                raise ValidationError({name: 'Enter an id.'})
            if name == 'supplier':
                qs = qs.filter(
                    source=StockLot.PURCHASE,
                    reference__in=PurchaseReceipt.objects.filter(
                        business=business, purchase__supplier_id=value,
                    ).values('receipt_no'),
                )
            else:
                qs = qs.filter(**{f'{name}_id': value})
        for name, lookup in (
            ('item_code', 'item__code__icontains'),
            ('item_name', 'item__name__icontains'),
        ):
            text = params.get(name, '').strip()
            if text:
                qs = qs.filter(**{lookup: text})
        order_no = params.get('order_no', '').strip()
        if order_no:
            qs = qs.filter(
                source=StockLot.PURCHASE,
                reference__in=PurchaseReceipt.objects.filter(
                    business=business, purchase__order_no__icontains=order_no,
                ).values('receipt_no'),
            )
        reference = params.get('reference', '').strip()
        if reference:
            qs = qs.filter(source=StockLot.PURCHASE, reference__icontains=reference)
        if params.get('source'):
            qs = qs.filter(source=params['source'])
        qs = filter_local_dates(qs, 'received_at', params.get('from'), params.get('to'))

        page = self.paginate_queryset(qs)
        return self.get_paginated_response(_history_rows(page))

    def post(self, request):
        serializer = StockInSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        purchase, receipt = serializer.save()
        data = serializer.validated_data
        total = sum(line['quantity'] * line['unit_cost'] for line in data['lines'])
        return Response(
            {
                'source': data['source'],
                'purchase': purchase.id if purchase else None,
                'order_no': purchase.order_no if purchase else None,
                'receipt_no': receipt.receipt_no if receipt else None,
                'line_count': len(data['lines']),
                'total_cost': f'{total:.2f}',
            },
            status=status.HTTP_201_CREATED,
        )


def _history_rows(lots):
    lines = {lot.pk: services._receipt_line(lot) for lot in lots}
    return StockInHistorySerializer(lots, many=True, context={'lines': lines}).data


class StockInDetailView(APIView):
    """``PATCH``/``DELETE /api/stock-ins/{id}/`` — correct or remove one past
    stock-in (business_admin). See :func:`core.services.edit_stock_in`."""

    permission_classes = [IsBusinessAdmin]

    def _edit(self, request, pk, **changes):
        lot = get_object_or_404(
            StockLot, pk=pk, business=request.user.business,
            source__in=services.STOCK_IN_SOURCES,
        )
        try:
            return services.edit_stock_in(
                business=request.user.business, lot=lot, user=request.user,
                **changes,
            )
        except ValueError as exc:
            raise ValidationError({'detail': str(exc)})

    def patch(self, request, pk):
        serializer = StockInEditSerializer(
            data=request.data, context={'request': request}
        )
        serializer.is_valid(raise_exception=True)
        lot = self._edit(request, pk, **serializer.validated_data)
        return Response(_history_rows([lot])[0])

    def delete(self, request, pk):
        self._edit(request, pk, quantity=0)
        return Response(status=status.HTTP_204_NO_CONTENT)


class StockLotViewSet(TenantModelViewSet):
    """Read-only FIFO lot registry (manager+)."""

    queryset = StockLot.objects.select_related(
        'business', 'item', 'branch'
    ).all()
    serializer_class = StockLotSerializer
    permission_classes = [IsManagerOrAbove]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['item', 'branch', 'source', 'item__category']
    ordering_fields = ['received_at', 'quantity_remaining']
    # Lots change only through sales, receipts and adjustments (B-03).
    http_method_names = ['get', 'head', 'options']

    def get_queryset(self):
        qs = super().get_queryset()
        # Filter lots of inactive items out of the default list.
        return qs


class StockMovementViewSet(TenantModelViewSet):
    """Read-only audit trail of stock movements (manager+)."""

    queryset = StockMovement.objects.select_related(
        'business', 'item', 'branch', 'created_by'
    ).all()
    serializer_class = StockMovementSerializer
    permission_classes = [IsManagerOrAbove]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['item', 'branch', 'type']
    ordering_fields = ['created_at']
    # Audit trail: never writable through the API (B-03).
    http_method_names = ['get', 'head', 'options']