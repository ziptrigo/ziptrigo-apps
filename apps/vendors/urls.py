from django.urls import path

from . import views

app_name = 'vendors'

urlpatterns = [
    path('', views.vendors_page, name='list'),
    path('list/', views.vendor_list, name='list-partial'),
    path('suggest/', views.vendor_suggest, name='suggest'),
    path('vet/', views.vendor_vet, name='vet'),
    path('merge/', views.vendor_merge, name='merge'),
    path('<int:vendor_id>/', views.vendor_detail, name='detail'),
    path('<int:vendor_id>/rename/', views.vendor_rename, name='rename'),
    path('<int:vendor_id>/aliases/', views.vendor_alias_add, name='alias-add'),
    path(
        '<int:vendor_id>/aliases/<int:alias_id>/remove/',
        views.vendor_alias_remove,
        name='alias-remove',
    ),
    path('<int:vendor_id>/delete/', views.vendor_delete, name='delete'),
]
