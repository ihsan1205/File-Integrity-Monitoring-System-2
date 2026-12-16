
from winotify import Notification, audio

def send_alert(file_name, event_type):

    try:
        toast = Notification(
            app_id="FIM Security System",
            title="FIM Security Alert!",
            msg=f"{event_type}: {file_name}",
            duration="long"
        )

        toast.set_audio(audio.Default, loop=False)
        toast.show()

        print("Notification sent successfully!")

    except Exception as error:
        print("Notification Error:", error)


if __name__ == "__main__":
    print("Testing FIM Desktop Notification...")
    send_alert("database_test.txt.txt", "MODIFIED")
