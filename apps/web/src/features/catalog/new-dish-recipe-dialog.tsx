"use client";

import { ErrorState, LoadingState } from "@/components/page-states";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { loadIngredients } from "@/features/catalog/dish-detail";
import { RecipeEditor } from "@/features/catalog/recipe-editor";
import { useResource } from "@/lib/use-resource";

/** Step 2 of creating a dish: its first recipe, entered right after the dish is saved. */
export function NewDishRecipeDialog({
  dish,
  onClose,
}: {
  dish: { MaMon: number; TenMon: string };
  onClose: () => void;
}) {
  const ingredients = useResource(loadIngredients);

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Công thức món {dish.TenMon}</DialogTitle>
          <DialogDescription>
            Bước 2/2: chọn nguyên liệu và định lượng cho một suất. Món chưa có
            công thức sẽ chưa bán được.
          </DialogDescription>
        </DialogHeader>
        {ingredients.status === "loading" ? (
          <LoadingState rows={2} />
        ) : ingredients.status === "error" ? (
          <ErrorState
            message={ingredients.message}
            onRetry={ingredients.reload}
          />
        ) : (
          <RecipeEditor
            dishId={dish.MaMon}
            ingredients={ingredients.data}
            canWrite
            currentRecipe={null}
            pendingRecipe={null}
            history={[]}
            initiallyEditing
            onChanged={onClose}
          />
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            Để sau
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
