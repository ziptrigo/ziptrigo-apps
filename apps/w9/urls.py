from django.urls import path

from . import views

app_name = 'w9'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('list/', views.w9_list, name='list'),
    path('sent/', views.bulk_mark_sent, name='bulk-sent'),
    # 1099 decisions, posted from a W-9's page and from a vendor's page.
    path('decisions/', views.decision_set, name='decision'),
    # "W-9 not needed" for a vendor (issue #381), posted from the Missing W-9 list and a vendor's page.
    path('vendors/<int:vendor_id>/not-needed/', views.not_needed_set, name='not-needed'),
    # Upload: the page, then two JSON endpoints the script calls around its direct S3 PUT.
    path('upload/', views.upload_page, name='upload'),
    path('upload/start/', views.upload_start, name='upload-start'),
    path('upload/<uuid:form_id>/complete/', views.upload_complete, name='upload-complete'),
    path('trash/', views.trash_page, name='trash'),
    # Accounting contacts, and sending W-9s to them (issue #360, phase 4).
    path('settings/', views.settings_page, name='settings'),
    path('settings/inbox/', views.inbox_update, name='inbox-update'),
    path('settings/regenerate/', views.inbox_regenerate, name='inbox-regenerate'),
    path('settings/contacts/reorder/', views.contact_reorder, name='contact-reorder'),
    path('settings/contacts/<uuid:contact_id>/edit/', views.contact_edit, name='contact-edit'),
    path(
        'settings/contacts/<uuid:contact_id>/delete/', views.contact_delete, name='contact-delete'
    ),
    path('shares/', views.shares_page, name='shares'),
    path('shares/new/', views.share_new, name='share-new'),
    path('shares/<uuid:share_id>/', views.share_detail, name='share'),
    path(
        'shares/<uuid:share_id>/recipients/<uuid:recipient_id>/resend/',
        views.share_resend,
        name='share-resend',
    ),
    path(
        'shares/<uuid:share_id>/recipients/<uuid:recipient_id>/remove/',
        views.share_recipient_remove,
        name='share-recipient-remove',
    ),
    path('shares/<uuid:share_id>/revoke/', views.share_revoke, name='share-revoke'),
    # Asking a vendor for a W-9 (issue #360, phase 5b).
    path('requests/', views.requests_page, name='requests'),
    path('requests/new/', views.request_new, name='request-new'),
    path('requests/<uuid:request_id>/', views.request_detail, name='request'),
    path('requests/<uuid:request_id>/edit/', views.request_edit, name='request-edit'),
    path('requests/<uuid:request_id>/resend/', views.request_resend, name='request-resend'),
    path('requests/<uuid:request_id>/revoke/', views.request_revoke, name='request-revoke'),
    # Exports (issue #360, phase 5c): the free CSV, the "Download files" dialog (GET) and its
    # confirmation (POST), the list, one export, its status panel, and the actions on it.
    path('export.csv', views.export_csv, name='export-csv'),
    path('exports/', views.exports_page, name='exports'),
    path('exports/new/', views.export_new, name='export-new'),
    path('exports/<uuid:export_id>/', views.export_detail, name='export-detail'),
    path('exports/<uuid:export_id>/panel/', views.export_panel, name='export-panel'),
    path(
        'exports/<uuid:export_id>/parts/<int:number>/download/',
        views.export_part_download,
        name='export-part-download',
    ),
    path('exports/<uuid:export_id>/delete/', views.export_delete, name='export-delete'),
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
