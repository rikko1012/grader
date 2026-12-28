"""Small generated images for local tests. Input fixtures never use a live picture."""
import pyvips as vips


def solid(w, h, color):
    return vips.Image.black(w, h).new_from_image(list(color)).copy(interpretation="srgb")


def size(image):
    return image.width, image.height


def jpeg(size=(800, 600), gps=True, color=(30, 120, 200), orientation=1):
    im = solid(*size, color)
    if gps:
        for tag, value in (("ifd0-Make", "PhoneMaker"), ("ifd3-GPSLatitudeRef", "N"),
                           ("ifd3-GPSLatitude", "51/1 30/1 12/1"), ("ifd3-GPSLongitudeRef", "W"),
                           ("ifd3-GPSLongitude", "0/1 7/1 40/1")):
            im.set_type(vips.GValue.gstr_type, "exif-" + tag, value)
        im.set_type(vips.GValue.gint_type, "orientation", orientation)
    return im.jpegsave_buffer(keep="exif" if gps else "none")
