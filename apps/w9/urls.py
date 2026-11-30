from django.urls import path

from . import views

app_name = 'w9'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('list/', views.w9_list, name='list'),
    path('sent/', views.bulk_mark_sent, name='bulk-sent'),
    # 1099 decisions, posted from a W-9's page and from a vendor's page.
    path('decisions/', views.decision_set, name='decision'),
    # Upload: the page, then two JSON endpoints the script calls around its direct S3 PUT.
    path('upload/', views.upload_page, name='upload'),
    path('upload/start/', views.upload_start, name='upload-start'),
    path('upload/<uuid:form_id>/complete/', views.upload_complete, name='upload-complete'),
    path('trash/', views.trash_page, name='trash'),
    # One W-9: the page (GET) and its form (POST), then the actions on it.
    path('<uuid:form_id>/', views.detail, name='detail'),
    path('<uuid:form_id>/download/', views.download, name='download'),
    path('<uuid:form_id>/fill-in/', views.fill_in_form, name='fill-in'),
    path('<uuid:form_id>/reprocess/', views.reprocess_form, name='reprocess'),
    path('<uuid:form_id>/sent/', views.send_mark, name='mark-sent'),
    path('<uuid:form_id>/unsent/', views.send_unmark, name='mark-unsent'),
    path('<uuid:form_id>/trash/', views.trash_form, name='trash-form'),
    path('<uuid:form_id>/restore/', views.restore_form, name='restore'),
    path('<uuid:form_id>/delete/', views.delete_form_forever, name='delete'),
]
