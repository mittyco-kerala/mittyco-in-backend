from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("myapp", "0041_dashboard_shipping_integration_config")]

    operations = [
        migrations.AlterField(
            model_name="order",
            name="fulfillment_provider",
            field=models.CharField(
                choices=[("prodinent", "Prodinent"), ("india_post", "India Post API"), ("delhivery", "Delhivery")],
                default="prodinent",
                max_length=20,
            ),
        ),
        migrations.AddField(model_name="order", name="delhivery_waybill", field=models.CharField(blank=True, max_length=32, null=True, unique=True)),
        migrations.AddField(model_name="order", name="delhivery_booking_status", field=models.CharField(blank=True, max_length=32)),
        migrations.AddField(model_name="order", name="delhivery_tracking_status", field=models.CharField(blank=True, max_length=100)),
        migrations.AddField(model_name="order", name="delhivery_tracking_events", field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name="order", name="delhivery_last_error", field=models.TextField(blank=True)),
        migrations.AddField(model_name="order", name="delhivery_booked_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="order", name="delhivery_tracking_last_synced_at", field=models.DateTimeField(blank=True, null=True)),
    ]
