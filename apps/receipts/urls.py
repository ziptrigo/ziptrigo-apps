from django.urls import path

from . import views

app_name = 'receipts'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('list/', views.receipt_list, name='list'),
    path('export.csv', views.export_csv, name='export'),
    # Exports ("Download files", issue #315): the dialog (GET) and its confirmation (POST), the list,
    # one export, its status panel, and the actions on it.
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
    # Reports (issue #351): the page, its htmx partial and the three downloads.
    path('reports/', views.reports_page, name='reports'),
    path('reports/list/', views.report_list, name='report-list'),
    path('reports/export.csv', views.report_csv, name='report-csv'),
    path('reports/export.xlsx', views.report_xlsx, name='report-xlsx'),
    path('reports/export.pdf', views.report_pdf, name='report-pdf'),
    # Upload: the page, then two JSON endpoints the script calls around its direct S3 PUT.
    path('upload/', views.upload_page, name='upload'),
    path('upload/start/', views.upload_start, name='upload-start'),
    path('upload/<uuid:receipt_id>/complete/', views.upload_complete, name='upload-complete'),
    # Merging receipts into one with several pages (issue #383): the dialog (GET) and its
    # confirmation (POST), the "will read" block, and from one receipt the picker, the split dialog
    # and the dismissal of the dashboard's notice of an automatic merge.
    path('merge/', views.merge_new, name='merge-new'),
    path('merge/preview/', views.merge_preview, name='merge-preview'),
    path('trash/', views.trash_page, name='trash'),
    # Settings: the address, accepted senders and currency, and the category editor.
    path('settings/', views.settings_page, name='settings'),
    path('settings/regenerate/', views.regenerate_address, name='regenerate'),
    path('settings/inbox/', views.update_inbox, name='settings-inbox'),
    path('settings/auto-crop/', views.update_auto_crop, name='settings-auto-crop'),
    path('settings/shrink/', views.update_shrink, name='settings-shrink'),
    path('settings/shrink-all/', views.shrink_all_files, name='settings-shrink-all'),
    path('settings/categories/', views.category_create, name='category-create'),
    path(
        'settings/categories/<int:category_id>/rename/',
        views.category_rename,
        name='category-rename',
    ),
    path('settings/categories/<int:category_id>/move/', views.category_move, name='category-move'),
    path(
        'settings/categories/<int:category_id>/delete/',
        views.category_delete,
        name='category-delete',
    ),
    # One receipt: the page (GET) and its form (POST), then the actions on it.
    path('<uuid:receipt_id>/', views.detail, name='detail'),
    path('<uuid:receipt_id>/body/', views.body_view, name='body'),
    path('<uuid:receipt_id>/download/', views.download, name='download'),
    path('<uuid:receipt_id>/reprocess/', views.reprocess_receipt, name='reprocess'),
    path('<uuid:receipt_id>/merge/', views.merge_pick, name='merge-pick'),
    path('<uuid:receipt_id>/merge/seen/', views.merge_seen, name='merge-seen'),
    path('<uuid:receipt_id>/split/', views.split, name='split'),
    path('<uuid:receipt_id>/pages/reorder/', views.reorder, name='reorder-pages'),
    path('<uuid:receipt_id>/move/<slug:target>/', views.move_to_target, name='move'),
    path('<uuid:receipt_id>/rename/', views.rename_receipt_file, name='rename-file'),
    path('<uuid:receipt_id>/image-edit/', views.edit_image, name='image-edit'),
    path('<uuid:receipt_id>/image-edit/auto/', views.auto_crop_image, name='image-autocrop'),
    path('<uuid:receipt_id>/shrink/', views.shrink_file, name='shrink'),
    path('<uuid:receipt_id>/shrink/undo/', views.undo_shrink, name='shrink-undo'),
    # The receipt page's vendor field (the Vendors pages are `apps.vendors`').
    path('<uuid:receipt_id>/vendor/vet/', views.vet_vendor, name='vet-vendor'),
    path('<uuid:receipt_id>/trash/', views.trash_receipt, name='trash-receipt'),
    path('<uuid:receipt_id>/restore/', views.restore_receipt, name='restore'),
    path('<uuid:receipt_id>/delete/', views.delete_receipt_forever, name='delete'),
    path(
        '<uuid:receipt_id>/dismiss-duplicate/',
        views.dismiss_duplicate_flag,
        name='dismiss-duplicate',
    ),
]
