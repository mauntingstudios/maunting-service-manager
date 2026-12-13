import { CosmeticCatalogManager } from '@/components/cosmetics/CosmeticCatalogManager'

export interface PassCosmeticsTabProps {
  onOpenShopCosmetics?: () => void
}

export function PassCosmeticsTab({ onOpenShopCosmetics }: PassCosmeticsTabProps = {}) {
  return <CosmeticCatalogManager mode="pass" onOpenShopCosmetics={onOpenShopCosmetics} />
}
