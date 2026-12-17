"""图片校验与规范化：上传、导入和备份恢复共用。"""
import io

ALLOWED_IMAGE_FORMATS = {'JPEG', 'PNG', 'WEBP', 'BMP', 'GIF'}
# 低分辨率判定：公式碎片、水印小图标通常只有几十像素；真实题图至少满足此下限。
MIN_IMAGE_SIDE = 32
MIN_IMAGE_AREA = 1024
# 入站像素上限，避免压缩炸弹把小文件解成超大位图。
MAX_INPUT_PIXELS = 25_000_000
# 保存上限：长边缩放，页面布局再用 CSS 限制显示尺寸。
MAX_STORED_SIDE = 1600
MAX_STORED_BYTES = 8 * 1024 * 1024
MAX_IMAGES_PER_SECTION = 3
IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif'}


class ImageValidationError(ValueError):
    """图片不可接受（格式、损坏或分辨率不足）。"""


def _format_name(image):
    return (getattr(image, 'format', '') or '').upper()


def _ensure_dimensions(width, height):
    if width <= 0 or height <= 0:
        raise ImageValidationError('图片尺寸无效')
    if width * height > MAX_INPUT_PIXELS:
        raise ImageValidationError('图片像素过大，请压缩后再上传')
    if min(width, height) < MIN_IMAGE_SIDE or width * height < MIN_IMAGE_AREA:
        raise ImageValidationError(
            f'图片分辨率过低，至少需要 {MIN_IMAGE_SIDE}×{MIN_IMAGE_SIDE} 像素；请重新拍照或上传更清晰的图片'
        )


def _open_checked(raw):
    """读取文件头后、真正分配像素内存前先做像素上限检查。

    PIL 在函数内导入而不是模块级缓存：测试工具会用 patch.dict(sys.modules)
    重新导入 app，模块级缓存会拿到已被替换的旧 PIL 模块实例。
    """
    from PIL import Image
    image = Image.open(io.BytesIO(raw))
    try:
        width, height = image.size
        if width * height > MAX_INPUT_PIXELS:
            raise ImageValidationError('图片像素过大，请压缩后再上传')
        return image
    except Exception:
        image.close()
        raise


def inspect_image(raw):
    """校验图片能真实解码、格式在白名单内、分辨率达标。返回基础信息。"""
    if not raw:
        raise ImageValidationError('图片内容为空')
    from PIL import Image, UnidentifiedImageError
    try:
        image = _open_checked(raw)
        try:
            fmt = _format_name(image)
            width, height = image.size
            if fmt not in ALLOWED_IMAGE_FORMATS:
                raise ImageValidationError('只支持 jpg、jpeg、png、webp、bmp、gif 图片')
            _ensure_dimensions(width, height)
            image.verify()
        finally:
            image.close()
        image = _open_checked(raw)
        try:
            image.seek(0)
            image.load()
        finally:
            image.close()
        return {'format': fmt, 'width': width, 'height': height}
    except ImageValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageValidationError('图片像素过大，请压缩后再上传') from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError) as exc:
        raise ImageValidationError('图片文件已损坏或不是有效图片') from exc


def validate_image_bytes(raw):
    return inspect_image(bytes(raw or b''))


def _encode(image, fmt):
    out = io.BytesIO()
    if fmt == 'JPEG':
        image.convert('RGB').save(out, format='JPEG', quality=85, optimize=True)
    elif fmt == 'WEBP':
        image.save(out, format='WEBP', quality=85, method=4)
    else:
        image.save(out, format='PNG', optimize=True)
    return out.getvalue()


def normalize_image(raw, *, max_side=MAX_STORED_SIDE):
    """把合法图片转正、压到安全尺寸并重新编码，返回可直接落盘的字节与扩展名。"""
    info = inspect_image(raw)
    source_format = info['format']
    from PIL import Image, ImageOps
    try:
        with _open_checked(raw) as source:
            source.seek(0)
            orientation = 1
            try:
                orientation = source.getexif().get(274, 1) or 1
            except Exception:
                orientation = 1
            width, height = source.size
            # 已在尺寸/体积上限内且无需旋转的图片原样保存，避免无谓重编码损失清晰度。
            if (max(width, height) <= max_side and len(raw) <= MAX_STORED_BYTES
                    and orientation in (1, None)):
                ext = {'JPEG': '.jpg', 'PNG': '.png', 'WEBP': '.webp',
                       'BMP': '.bmp', 'GIF': '.gif'}.get(source_format, '.img')
                return {
                    'data': raw,
                    'ext': ext,
                    'width': width,
                    'height': height,
                    'format': source_format,
                    'resized': False,
                    'original_format': source_format,
                    'bytes': len(raw),
                }
            try:
                oriented = ImageOps.exif_transpose(source)
            except Exception:
                oriented = source.copy()
            if getattr(oriented, 'is_animated', False):
                oriented.seek(0)
            width, height = oriented.size
            resized = False
            if max(width, height) > max_side:
                oriented.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                width, height = oriented.size
                resized = True
            if source_format == 'JPEG':
                target_format, extension = 'JPEG', '.jpg'
                prepared = oriented.convert('RGB')
            elif source_format == 'WEBP':
                target_format, extension = 'WEBP', '.webp'
                has_alpha = oriented.mode in ('RGBA', 'LA') or 'transparency' in oriented.info
                prepared = oriented.convert('RGBA') if has_alpha else oriented.convert('RGB')
            else:
                target_format, extension = 'PNG', '.png'
                has_alpha = oriented.mode in ('RGBA', 'LA', 'PA') or 'transparency' in oriented.info
                prepared = oriented.convert('RGBA') if has_alpha else oriented.convert('RGB')
            data = _encode(prepared, target_format)
            # 透明大图、高复杂度 PNG 可能仍然很大；回退成有损压缩并进一步缩小。
            if len(data) > MAX_STORED_BYTES and target_format == 'PNG':
                prepared.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                width, height = prepared.size
                data = _encode(prepared, 'WEBP')
                target_format, extension = 'WEBP', '.webp'
                resized = True
            if len(data) > MAX_STORED_BYTES:
                prepared.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                width, height = prepared.size
                data = _encode(prepared, 'JPEG')
                target_format, extension = 'JPEG', '.jpg'
                resized = True
            return {
                'data': data,
                'ext': extension,
                'width': width,
                'height': height,
                'format': target_format,
                'resized': resized,
                'original_format': source_format,
                'bytes': len(data),
            }
    except ImageValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageValidationError('图片像素过大，请压缩后再上传') from exc
    except Exception as exc:
        raise ImageValidationError('图片文件已损坏或无法处理') from exc


def normalize_image_file(file_storage):
    raw = file_storage.stream.read()
    try:
        file_storage.stream.seek(0)
    except Exception:
        pass
    return normalize_image(raw)


def validate_stored_image(path):
    """校验磁盘上已有图片仍满足分辨率与解码要求。"""
    with open(path, 'rb') as source:
        return inspect_image(source.read())
