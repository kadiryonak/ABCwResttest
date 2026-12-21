import random

from ..evaluation.budget import RequestBudgetExceeded
from ..representation.candidates import mutate_candidate

random.seed(42)


class ABC:

    def __init__(self, population_size, lower_bound,
                 upper_bound, fitness_function, limit, sampling_function,
                 mutation_function=None):

        # Kontrol parametreleri.
        self.population_size = population_size
        self.lower_bound = lower_bound
        self.upper_bound = upper_bound
        self.limit = limit
        self.sampling_function = sampling_function
        self.mutation_function = mutation_function

        # Probleme özel fitness fonksiyonu.
        self.fitness_function = fitness_function

        # Başlangıç popülasyonunu oluştur.
        self.population = [
            self.sampling_function()
            for _ in range(self.population_size)
        ]

        # Adayların fitness değerleri.
        self.fitness_scores = []

        # Başarısız iyileştirme sayaçları.
        self.trials = [0] * self.population_size

        # Şimdiye kadar bulunan en iyi çözüm.
        self.best_candidate = None
        self.best_fitness = float("-inf")
        self.budget_exhausted = False

    def evaluate_population(self):

        # Önceki fitness değerlerini temizle.
        self.fitness_scores = []

        for x in self.population:

            fitness = self.evaluate_candidate(x)

            self.fitness_scores.append(fitness)

    def evaluate_candidate(self, x):

        return self.fitness_function(x)
    def generate_neighbor(self, i):
        k = random.choice([
            j for j in range(self.population_size) if j != i
        ])
        if self.mutation_function is not None:
            return self.mutation_function(self.population[i], self.population[k])
        return mutate_candidate(
            self.population[i], self.population[k],
            lower_bound=self.lower_bound, upper_bound=self.upper_bound,
        )

    def greedy_selection(self, i, new_candidate, new_fitness):

        # Yeni aday mevcut adaydan daha iyi mi?
        if new_fitness > self.fitness_scores[i]:

            self.population[i] = new_candidate
            self.fitness_scores[i] = new_fitness

            # İyileşme gerçekleşti.
            self.trials[i] = 0

            return True

        # İyileşme gerçekleşmedi.
        self.trials[i] += 1

        return False

    def employed_bee_phase(self):

        # Her aday üzerinde komşuluk araması yap.
        for i in range(self.population_size):

            old_candidate = self.population[i]

            # Komşu çözüm üret.
            new_candidate = self.generate_neighbor(i)

            # Yeni çözümü değerlendir.
            new_fitness = self.evaluate_candidate(new_candidate)

            # Açgözlü seçim uygula.
            accepted = self.greedy_selection(
                i, new_candidate, new_fitness
            )

            print(f"Old: {old_candidate}, New: {new_candidate}, "
                  f"Accepted: {accepted}")

    def onlooker_bee_phase(self):

        # Fitness değerlerinin toplamı.
        total_fitness = sum(self.fitness_scores)

        # Seçilme olasılıklarını hesapla.
        probabilities = (
            [f / total_fitness for f in self.fitness_scores]
            if total_fitness > 0 else [1 / self.population_size] * self.population_size
        )

        print("Probabilities:", probabilities)

        # Popülasyon büyüklüğü kadar gözcü arı.
        for _ in range(self.population_size):

            # Fitness'a bağlı ağırlıklı rastgele seçim.
            i = random.choices(
                range(self.population_size),
                weights=probabilities,
                k=1
            )[0]

            old_candidate = self.population[i]

            # Komşu çözüm üret.
            new_candidate = self.generate_neighbor(i)

            # Yeni çözümü değerlendir.
            new_fitness = self.evaluate_candidate(new_candidate)

            # Açgözlü seçim uygula.
            accepted = self.greedy_selection(
                i, new_candidate, new_fitness
            )

            print(f"Old: {old_candidate}, New: {new_candidate}, "
                  f"Accepted: {accepted}")

    def scout_bee_phase(self):

        # En fazla başarısız denemeye sahip adayın indeksi.
        i = self.trials.index(max(self.trials))

        # Limit değerine ulaşıldı mı?
        if self.trials[i] >= self.limit:

            old_candidate = self.population[i]

            # OpenAPI'ye uygun yeni bir HTTP çağrısı üret.
            new_candidate = self.sampling_function()

            # Eski adayı yeni adayla değiştir.
            self.population[i] = new_candidate

            # Yeni adayı değerlendir.
            self.fitness_scores[i] = self.evaluate_candidate(
                new_candidate
            )

            # Deneme sayacını sıfırla.
            self.trials[i] = 0

            print(f"Abandoned: {old_candidate}, "
                  f"New candidate: {new_candidate}")

        else:
            print("Scout not triggered.")

    def update_best(self):

        # Mevcut popülasyonun en iyi adayını bul.
        best_index = self.fitness_scores.index(
            max(self.fitness_scores)
        )

        # Global en iyi çözüme göre karşılaştır.
        if self.fitness_scores[best_index] > self.best_fitness:

            self.best_candidate = self.population[best_index]
            self.best_fitness = self.fitness_scores[best_index]

    def _run_with_budget(self, phase):
        try:
            phase()
        except RequestBudgetExceeded as exc:
            self.budget_exhausted = True
            if self.fitness_scores:
                self.update_best()
            print(exc)
            return False
        return True

    def run(self, max_iterations, target_fitness=None):

        print("Initial population:", self.population)

        # Başlangıç popülasyonunu değerlendir.
        if not self._run_with_budget(self.evaluate_population):
            return self.best_candidate, self.best_fitness

        # İlk global en iyi çözümü belirle.
        self.update_best()
        if target_fitness is not None and self.best_fitness >= target_fitness:
            print("Target reached in the initial population.")
            return self.best_candidate, self.best_fitness

        # Ana optimizasyon döngüsü.
        for iteration in range(max_iterations):

            print(f"\n========== Iteration {iteration + 1} ==========")

            # Görevli arı fazı.
            print("\nEmployed Bee Phase:")
            if not self._run_with_budget(self.employed_bee_phase):
                break
            self.update_best()
            if target_fitness is not None and self.best_fitness >= target_fitness:
                print("Target reached in the employed bee phase.")
                break

            # Gözcü arı fazı.
            print("\nOnlooker Bee Phase:")
            if not self._run_with_budget(self.onlooker_bee_phase):
                break

            # Scout öncesinde en iyi çözümü kaydet.
            self.update_best()
            if target_fitness is not None and self.best_fitness >= target_fitness:
                print("Target reached in the onlooker bee phase.")
                break

            # Kâşif arı fazı.
            print("\nScout Bee Phase:")
            if not self._run_with_budget(self.scout_bee_phase):
                break

            # Scout sonrası en iyi çözümü güncelle.
            self.update_best()
            if target_fitness is not None and self.best_fitness >= target_fitness:
                print("Target reached in the scout bee phase.")
                break

            # İterasyon sonuçlarını yazdır.
            print("\nPopulation:", self.population)
            print("Fitness scores:", self.fitness_scores)
            print("Trials:", self.trials)
            print("Best candidate:", self.best_candidate)
            print("Best fitness:", self.best_fitness)

        # Optimizasyon sonucunu döndür.
        return self.best_candidate, self.best_fitness

