import { CosmeticCatalogManager } from '@/components/cosmetics/CosmeticCatalogManager'
import { useHasPermission } from '@/hooks/useHasPermission'

/**
 * Shop-Sortiment -> Kosmetik:
 * Verwaltet Verkaufspreis (€), Shop-Sichtbarkeit und Katalog-Upload unabhängig vom Pass-Status.
 */
export function ShopCosmeticsEditor() {
  const canWrite =
    useHasPermission('panel.settings.write') || useHasPermission('shop.write')

  return <CosmeticCatalogManager mode="shop" canWrite={canWrite} />
}
