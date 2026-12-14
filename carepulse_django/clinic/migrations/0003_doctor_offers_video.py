from django.db import migrations, models


def keep_existing_video_availability(apps, schema_editor):
    Doctor = apps.get_model("clinic", "Doctor")
    Doctor.objects.using(schema_editor.connection.alias).filter(video_fee__gte=1).update(offers_video=True)


class Migration(migrations.Migration):
    dependencies = [("clinic", "0002_track_checkout_release")]

    operations = [
        migrations.AddField(
            model_name="doctor",
            name="offers_video",
            field=models.BooleanField(default=False, verbose_name="Offer video visits"),
        ),
        migrations.RunPython(keep_existing_video_availability, migrations.RunPython.noop),
    ]
