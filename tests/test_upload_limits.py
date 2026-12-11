"""Large valid images reach storage; the individual 6 MiB guard still applies."""
import io
import random
import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage

from app.services.image_storage import ImageStorageError, MAX_IMAGE_BYTES, save_product_image


def test_valid_png_over_one_mib_can_be_stored(app, tmp_path):
    raw = io.BytesIO()
    Image.frombytes('RGB', (800, 800), random.Random(42).randbytes(800 * 800 * 3)).save(raw, format='PNG')
    assert 1024 * 1024 < raw.tell() < MAX_IMAGE_BYTES
    raw.seek(0)
    directory = tmp_path / 'uploads' / 'products'
    app.static_folder = str(tmp_path)
    app.config.update(UPLOAD_STORAGE='local', PRODUCT_UPLOAD_DIR=str(directory))
    with app.test_request_context():
        url = save_product_image(FileStorage(stream=raw, filename='large.png', content_type='image/png'))
    saved = directory / url.rsplit('/', 1)[-1]
    with Image.open(saved) as image:
        assert image.format == 'WEBP' and image.size == (800, 800)
    response = app.test_client().get(url)
    assert response.status_code == 200 and response.mimetype == 'image/webp'
    assert response.data == saved.read_bytes()


def test_image_above_six_mib_is_rejected_without_writing(app, tmp_path):
    app.config.update(UPLOAD_STORAGE='local', PRODUCT_UPLOAD_DIR=str(tmp_path))
    upload = FileStorage(stream=io.BytesIO(b'x' * (MAX_IMAGE_BYTES + 1)), filename='too-large.png')
    with app.test_request_context(), pytest.raises(ImageStorageError, match='6 MB'):
        save_product_image(upload)
    assert not list(tmp_path.iterdir())
