from rest_framework import serializers
from django.db.models import Q
from django.utils import timezone
from .models import PasswordEntry, Folder, Category, Tag, Vault, Share


class FolderSerializer(serializers.ModelSerializer):
    entry_count = serializers.SerializerMethodField()

    class Meta:
        model = Folder
        fields = ['id', 'name', 'parent', 'icon', 'color', 'entry_count', 'created_at']
        read_only_fields = ['id', 'created_at']

    def get_entry_count(self, obj):
        return obj.entries.filter(is_deleted=False, is_obsolete=False).count()


class CategorySerializer(serializers.ModelSerializer):
    entry_count = serializers.SerializerMethodField()

    class Meta:
        model = Category
        fields = ['id', 'name', 'icon', 'color', 'entry_count', 'created_at']

    def get_entry_count(self, obj):
        return obj.entries.filter(is_deleted=False, is_obsolete=False).count()


class TagSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ['id', 'name', 'color', 'created_at']


class PasswordEntryListSerializer(serializers.ModelSerializer):
    folder_name = serializers.CharField(source='folder.name', read_only=True)
    category_name = serializers.CharField(source='category.name', read_only=True)
    shared_by_email = serializers.SerializerMethodField()
    permission = serializers.SerializerMethodField()
    has_totp = serializers.SerializerMethodField()
    totp = serializers.SerializerMethodField()

    class Meta:
        model = PasswordEntry
        fields = [
            'id', 'name', 'url', 'folder_name', 'category_name',
            'sensitivity', 'is_favorite', 'is_deleted',
            'last_accessed', 'access_count', 'version',
            'expires_at', 'created_at', 'updated_at',
            'shared_by_email', 'permission', 'has_totp', 'totp',
        ]

    def get_has_totp(self, obj):
        return bool(self.get_totp(obj))

    def get_totp(self, obj):
        # Se guarda en el objeto: cada descifrado Argon2 es costoso.
        if not hasattr(obj, '_current_totp'):
            try:
                obj._current_totp = obj.get_current_totp()
            except Exception:
                obj._current_totp = ''
        return obj._current_totp

    def _received_share(self, obj):
        """Compartición por la que el usuario ve el registro; None si es suyo."""
        user = self.context['request'].user
        if obj.vault.user_id == user.pk:
            return None
        return Share.objects.filter(
            Q(shared_with_user=user) | Q(shared_with_group__members=user),
            Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()),
            entry=obj, is_revoked=False,
        ).select_related('shared_by').first()

    def get_shared_by_email(self, obj):
        share = self._received_share(obj)
        return share.shared_by.email if share else None

    def get_permission(self, obj):
        share = self._received_share(obj)
        return share.permission if share else None


class PasswordEntrySerializer(serializers.ModelSerializer):
    username = serializers.SerializerMethodField()
    password = serializers.SerializerMethodField()
    notes = serializers.SerializerMethodField()
    tags = TagSerializer(many=True, read_only=True)
    has_totp = serializers.SerializerMethodField()
    totp = serializers.SerializerMethodField()

    class Meta:
        model = PasswordEntry
        fields = [
            'id', 'name', 'url', 'username', 'password', 'notes',
            'folder', 'category', 'tags',
            'sensitivity', 'is_favorite', 'is_deleted',
            'last_accessed', 'access_count', 'version',
            'expires_at', 'created_at', 'updated_at',
            'has_totp', 'totp',
        ]
        read_only_fields = ['id', 'last_accessed', 'access_count', 'version', 'created_at', 'updated_at']

    def get_username(self, obj):
        return obj.get_username()

    def get_password(self, obj):
        return obj.get_password()

    def get_notes(self, obj):
        return obj.get_notes()

    def get_has_totp(self, obj):
        return obj.has_totp

    def get_totp(self, obj):
        return obj.get_current_totp() or ''


class ShareSerializer(serializers.ModelSerializer):
    class Meta:
        model = Share
        fields = '__all__'
        read_only_fields = ['id', 'shared_by', 'created_at', 'is_revoked', 'revoked_at']


class VaultSerializer(serializers.ModelSerializer):
    password_count = serializers.IntegerField(read_only=True)
    shared_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Vault
        fields = ['id', 'name', 'description', 'password_count', 'shared_count', 'created_at', 'updated_at']
