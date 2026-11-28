from assess.evidence import Detected, crop, main_person, select
from assess.find import Box
from assess.frames import ReadStats, is_live, read_frames


def test_frames_are_sampled_by_stream_time(video):
    stats = ReadStats()
    frames = list(read_frames(str(video), every_s=1.0, stats=stats))
    assert [round(f.time_s) for f in frames] == [0, 1, 2, 3]
    assert stats.decoded == 40 and stats.sampled == 4 and stats.ended == "end of file"
    assert stats.codec == "h264" and (stats.width, stats.height) == (320, 240)
    assert frames[0].image.size == (320, 240) and frames[0].image.mode == "RGB"
    assert frames[1].index == 10


def test_max_seconds_and_max_frames_stop_reading(video):
    stats = ReadStats()
    frames = list(read_frames(str(video), every_s=0.5, max_seconds=1.2, stats=stats))
    assert [f.time_s for f in frames] == [0.0, 0.5, 1.0] and stats.ended == "max seconds"
    stats = ReadStats()
    assert len(list(read_frames(str(video), every_s=0.5, max_frames=2, stats=stats))) == 2
    assert stats.ended == "max frames"


def test_start_skips_into_a_file_and_keeps_the_files_clock(video):
    stats = ReadStats()
    frames = list(read_frames(str(video), every_s=0.5, start_s=2.0, max_seconds=1.0, stats=stats))
    assert [f.time_s for f in frames] == [2.0, 2.5, 3.0]
    assert frames[0].index == 20


def test_live_sources_are_known_by_their_scheme():
    assert is_live("rtsp://127.0.0.1:8554/phone") and is_live("RTSP://x/y")
    assert not is_live("media/clip.webm")


def _frame(t, *boxes):
    return Detected(index=int(t * 10), time_s=t, boxes=list(boxes))


def test_select_takes_frames_with_a_person_spread_over_time():
    big = Box(0, 0, 600, 400, 0.9)
    small = Box(0, 0, 60, 40, 0.9)
    frames = [_frame(0.0), _frame(1.0, small), _frame(2.0, big), _frame(3.0), _frame(8.0, small), _frame(9.0, big), _frame(10.0, small)]
    chosen = select(frames, 1280, 720, count=2)
    assert [f.time_s for f in chosen] == [2.0, 9.0]  # the best of the early half, the best of the late half
    assert select([_frame(0.0), _frame(1.0)], 1280, 720) == []
    assert len(select(frames, 1280, 720, count=10)) == 5  # never a frame with no person


def test_select_prefers_a_sharp_frame_over_a_blurred_one(person_image):
    from PIL import ImageFilter

    from assess.evidence import sharpness

    blurred = person_image.filter(ImageFilter.GaussianBlur(8))
    assert sharpness(blurred) < sharpness(person_image) / 2
    box = Box(0, 0, 600, 400, 0.9)
    frames = [Detected(index=i, time_s=float(i), boxes=[box], sharpness=10.0) for i in range(6)]
    frames[0] = Detected(index=0, time_s=0.0, boxes=[Box(0, 0, 640, 420, 0.95)], sharpness=2.0)  # best box, but blurred
    chosen = select(frames, 1280, 720, count=2)
    assert chosen[0].time_s != 0.0


def test_main_person_weighs_confidence_and_size():
    near = Box(0, 0, 640, 360, 0.7)
    far = Box(0, 0, 40, 80, 0.95)
    assert main_person([far, near], 1280, 720) is near
    assert main_person([], 1280, 720) is None


def test_crop_keeps_room_around_the_person_and_stays_inside(person_image):
    c = crop(person_image, Box(600, 300, 640, 360, 0.9), pad=0.5)
    assert c.size == (60, 90)  # cut at the picture's right and bottom edge
